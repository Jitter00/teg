"""
VMs: create from base images in a libvirt storage pool, start/stop, networks, remove.

Every function here returns plain data (dicts and lists) and raises TegError for expected failures,
so the CLI and the MCP server can present results their own way. All disk and seed-ISO files are
created and deleted through the libvirt storage pool, so no root access is needed: membership of
the `libvirt` group is enough.
"""

import contextlib
import getpass
import os
import pwd
import re
import subprocess
import tempfile
import time
from pathlib import Path
from string import Template

import libvirt
from lxml import etree
from lxml.builder import E, ElementMaker

from teg.config import load_config
from teg.connection import connect
from teg.errors import TegError, not_found
from teg.network import network_names
from teg.validation import (
    validate_network_name,
    validate_ssh_public_key,
    validate_username,
    validate_vm_name,
)

DEVICE_SPECS = {
    "switch": {"memory_kib": 16777216, "vcpus": 4, "nic_model": "virtio"},
    "fortios": {"memory_kib": 2097152, "vcpus": 1, "nic_model": "e1000"},
    "srx": {"memory_kib": 4194304, "vcpus": 2, "nic_model": "virtio"},
    "ubuntu24": {
        "memory_kib": 2097152,
        "vcpus": 2,
        "nic_model": "virtio",
        "disk_bus": "virtio",
        "disk_size": "20G",
        "cloud_init": True,
    },
}

CLOUD_INIT_TEMPLATE = Path(__file__).parent / "cloud-init" / "user-data"
SSH_PUBLIC_KEY_CANDIDATES = (".ssh/id_ed25519.pub", ".ssh/id_rsa.pub")

# teg records what it created in the domain's <metadata>, under its own namespace.
META_NS = "https://github.com/Jitter00/teg"
META_PREFIX = "teg"

STATES = {
    libvirt.VIR_DOMAIN_NOSTATE: "no state",
    libvirt.VIR_DOMAIN_RUNNING: "running",
    libvirt.VIR_DOMAIN_BLOCKED: "blocked",
    libvirt.VIR_DOMAIN_PAUSED: "paused",
    libvirt.VIR_DOMAIN_SHUTDOWN: "shutting down",
    libvirt.VIR_DOMAIN_SHUTOFF: "shut off",
    libvirt.VIR_DOMAIN_CRASHED: "crashed",
    libvirt.VIR_DOMAIN_PMSUSPENDED: "suspended",
}

SHUTDOWN_TIMEOUT = 60  # seconds of graceful shutdown before forcing the VM off


# --- users, keys and cloud-init -------------------------------------------------------------


def invoking_user():
    """(username, home) of the real user, also when run via sudo."""
    username = os.environ.get("SUDO_USER") or getpass.getuser()
    try:
        home = pwd.getpwnam(username).pw_dir
    except KeyError:
        home = os.path.expanduser("~")
    return username, home


def find_ssh_public_key(path=None):
    """Contents of `path`, or of the invoking user's first default public key."""
    if path:
        candidates = [Path(path).expanduser()]
    else:
        home = Path(invoking_user()[1])
        candidates = [home / c for c in SSH_PUBLIC_KEY_CANDIDATES]
    for key_path in candidates:
        if key_path.is_file():
            key = key_path.read_text().strip()
            if key:
                return key
    raise TegError(
        f"no SSH public key found (looked in: {', '.join(map(str, candidates))}); pass one with --ssh-key"
    )


def render_cloud_init(vm_name, ssh_key, username, user_data_path=None):
    """Return (user_data, meta_data) for a NoCloud seed. Every value is validated first."""
    validate_vm_name(vm_name)
    validate_username(username)
    validate_ssh_public_key(ssh_key)
    template_path = Path(user_data_path) if user_data_path else CLOUD_INIT_TEMPLATE
    if not template_path.is_file():
        raise TegError(f"cloud-init user-data file {template_path} does not exist")
    user_data = Template(template_path.read_text()).safe_substitute(
        hostname=vm_name, username=username, ssh_key=ssh_key
    )
    meta_data = f"instance-id: {vm_name}\nlocal-hostname: {vm_name}\n"
    return user_data, meta_data


def build_seed_iso(user_data, meta_data, out_path):
    """Write a NoCloud seed ISO (volume label `cidata`) to out_path with genisoimage."""
    workdir = Path(out_path).parent
    for name, content in (("user-data", user_data), ("meta-data", meta_data)):
        (workdir / name).write_text(content)
    command = ["genisoimage", "-output", str(out_path), "-volid", "cidata", "-joliet", "-rock"]
    try:
        subprocess.run(
            [*command, "user-data", "meta-data"], check=True, capture_output=True, text=True, cwd=workdir
        )
    except FileNotFoundError as e:
        raise TegError("genisoimage is not installed (apt install genisoimage)") from e
    except subprocess.CalledProcessError as e:
        raise TegError(f"failed to build the cloud-init seed ISO: {e.stderr.strip()}") from e


# --- storage pool ---------------------------------------------------------------------------


def _pool(conn):
    name = load_config()["storage_pool"]
    try:
        pool = conn.storagePoolLookupByName(name)
        if not pool.isActive():
            pool.create(0)
        pool.refresh(0)  # pick up base images copied into the pool directory by hand
    except libvirt.libvirtError as e:
        raise TegError(f"storage pool '{name}' is not available: {e}") from e
    return pool


def _pool_path(pool):
    return etree.fromstring(pool.XMLDesc(0)).findtext("target/path")


def _base_image(pool, device_type):
    name = load_config()["images"].get(device_type)
    if not name:
        raise TegError(f"no base image configured for device type '{device_type}'")
    try:
        return pool.storageVolLookupByName(name)
    except libvirt.libvirtError:
        raise TegError(
            f"base image '{name}' for '{device_type}' is not in storage pool '{pool.name()}' "
            f"({_pool_path(pool)}); copy it there or set [images] in the teg config"
        ) from None


def _size_bytes(size):
    match = re.fullmatch(r"(\d+)([KMGT]?)", size)
    if not match:
        raise TegError(f"invalid disk size '{size}'")
    return int(match[1]) * 1024 ** "_KMGT".index(match[2] or "_")


def _create_overlay(pool, name, base, size_bytes):
    """A qcow2 volume backed by `base`, so the VM's disk only stores its own changes."""
    volume = E.volume(
        E.name(name),
        E.capacity(str(size_bytes), unit="bytes"),
        E.target(E.format(type="qcow2")),
        E.backingStore(E.path(base.path()), E.format(type="qcow2")),
    )
    return pool.createXML(etree.tostring(volume, encoding="unicode"), 0)


def _upload(conn, volume, local_path):
    """Copy a local file into a volume through libvirt (no write access to the pool needed)."""
    size = os.path.getsize(local_path)
    stream = conn.newStream(0)
    volume.upload(stream, 0, size, 0)
    with open(local_path, "rb") as f:
        stream.sendAll(lambda _stream, nbytes, fh: fh.read(nbytes), f)
    stream.finish()


def _create_seed_volume(conn, pool, name, iso_path):
    size = os.path.getsize(iso_path)
    volume = E.volume(E.name(name), E.capacity(str(size), unit="bytes"), E.target(E.format(type="raw")))
    vol = pool.createXML(etree.tostring(volume, encoding="unicode"), 0)
    try:
        _upload(conn, vol, iso_path)
    except libvirt.libvirtError:
        vol.delete(0)
        raise
    return vol


# --- domain XML -----------------------------------------------------------------------------


def domain_xml(name, device_type, disk_path, networks=(), seed_path=None, username=None, domain_type="kvm"):
    """The libvirt domain definition for a new VM. `networks` excludes `default`, which is always first."""
    specs = DEVICE_SPECS[device_type]
    nic = specs["nic_model"]
    devices = E.devices(
        E.disk(
            E.driver(name="qemu", type="qcow2"),
            E.source(file=disk_path),
            E.target(dev="vda", bus=specs.get("disk_bus", "ide")),
            type="file",
            device="disk",
        ),
    )
    if seed_path:
        devices.append(
            E.disk(
                E.driver(name="qemu", type="raw"),
                E.source(file=seed_path),
                E.target(dev="hdc", bus="ide"),
                E.readonly(),
                type="file",
                device="cdrom",
            )
        )
    for net in ["default", *networks]:
        devices.append(E.interface(E.source(network=net), E.model(type=nic), type="network"))
    devices.append(E.console(type="pty"))

    teg = ElementMaker(namespace=META_NS, nsmap={META_PREFIX: META_NS})
    meta = {"device_type": device_type}
    if username:
        meta["user"] = username
    domain = E.domain(
        E.name(name),
        E.metadata(teg.vm(**meta)),
        E.memory(str(specs["memory_kib"]), unit="KiB"),
        E.vcpu(str(specs["vcpus"]), placement="static"),
        E.os(E.type("hvm", arch="x86_64", machine="pc"), E.boot(dev="hd")),
        E.features(E.acpi(), E.apic()),
        E.cpu(mode="host-passthrough"),
        E.clock(offset="utc"),
        devices,
        type=domain_type,
    )
    return etree.tostring(domain, pretty_print=True, encoding="unicode")


def _xml(dom, persistent=True):
    flags = libvirt.VIR_DOMAIN_XML_INACTIVE if persistent and dom.isPersistent() else 0
    return etree.fromstring(dom.XMLDesc(flags))


def _teg_meta(root):
    """teg's metadata attributes, or {} for a VM teg didn't create."""
    element = root.find(f"metadata/{{{META_NS}}}vm")
    return dict(element.attrib) if element is not None else {}


def _interfaces(root):
    return [
        {
            "network": iface.find("source").get("network"),
            "mac": iface.find("mac").get("address") if iface.find("mac") is not None else None,
            "model": iface.find("model").get("type") if iface.find("model") is not None else None,
        }
        for iface in root.findall("devices/interface[@type='network']")
        if iface.find("source") is not None
    ]


# --- queries --------------------------------------------------------------------------------


def _lookup(conn, name):
    try:
        return conn.lookupByName(name)
    except libvirt.libvirtError:
        raise not_found("VM", name, [d.name() for d in conn.listAllDomains(0)]) from None


def _summary(dom):
    root = _xml(dom)
    meta = _teg_meta(root)
    return {
        "name": dom.name(),
        "state": STATES.get(dom.state()[0], "unknown"),
        "device_type": meta.get("device_type"),
        "managed_by_teg": bool(meta),
        "networks": [i["network"] for i in _interfaces(root)],
    }


def list_vms():
    with connect() as conn:
        return [_summary(d) for d in sorted(conn.listAllDomains(0), key=lambda d: d.name())]


def list_vm_names(flags=0):
    """VM names matching libvirt list flags, for shell completion; [] if libvirt is unavailable."""
    try:
        with connect() as conn:
            return sorted(d.name() for d in conn.listAllDomains(flags))
    except (TegError, libvirt.libvirtError):
        return []


def list_stopped_vm_names():
    return list_vm_names(libvirt.VIR_CONNECT_LIST_DOMAINS_INACTIVE)


def list_active_vm_names():
    return list_vm_names(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE)


def _addresses(dom):
    """MAC -> IP addresses from libvirt's DHCP leases (libvirt-managed networks only)."""
    if not dom.isActive():
        return {}
    try:
        leases = dom.interfaceAddresses(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE, 0)
    except libvirt.libvirtError:
        return {}
    return {
        (iface.get("hwaddr") or "").lower(): [a["addr"] for a in iface.get("addrs") or []]
        for iface in leases.values()
    }


def get_vm(name):
    """State, specs, interfaces with addresses, and how to log in (cloud-init VMs)."""
    with connect() as conn:
        dom = _lookup(conn, name)
        root = _xml(dom, persistent=False)
        meta = _teg_meta(root)
        addresses = _addresses(dom)
        interfaces = _interfaces(root)
        for iface in interfaces:
            iface["addresses"] = addresses.get((iface["mac"] or "").lower(), [])
        info = {
            **_summary(dom),
            "memory_mib": int(root.findtext("memory")) // 1024,
            "vcpus": int(root.findtext("vcpu")),
            "interfaces": interfaces,
        }
        ipv4 = [a for i in interfaces if i["network"] == "default" for a in i["addresses"] if ":" not in a]
        if meta.get("user") and ipv4:
            info["ssh"] = f"ssh {meta['user']}@{ipv4[0]}"
        return info


def list_networks(name):
    with connect() as conn:
        return [i["network"] for i in _interfaces(_xml(_lookup(conn, name)))]


def list_device_types():
    """Device types with their specs, base image and whether that image is in the pool."""
    images = load_config()["images"]
    try:
        with connect() as conn:
            present = {v.name() for v in _pool(conn).listAllVolumes(0)}
    except TegError:
        present = None
    return [
        {
            "device_type": device_type,
            "memory_mib": specs["memory_kib"] // 1024,
            "vcpus": specs["vcpus"],
            "nic_model": specs["nic_model"],
            "cloud_init": bool(specs.get("cloud_init")),
            "base_image": images.get(device_type),
            "base_image_present": None if present is None else images.get(device_type) in present,
        }
        for device_type, specs in sorted(DEVICE_SPECS.items())
    ]


# --- create ---------------------------------------------------------------------------------


def _available_memory_kib(conn):
    """Free + reclaimable host memory, or None if the driver can't tell."""
    try:
        stats = conn.getMemoryStats(libvirt.VIR_NODE_MEMORY_STATS_ALL_CELLS, 0)
    except libvirt.libvirtError:
        return None
    if "free" not in stats:
        return None
    return stats["free"] + stats.get("buffers", 0) + stats.get("cached", 0)


def create_vm(name, device_type="srx", networks=None, ssh_key_path=None, user_data_path=None):
    """Create and start a VM. Validates everything before changing the host; rolls back on failure."""
    validate_vm_name(name)
    if device_type not in DEVICE_SPECS:
        raise TegError(f"unknown device type '{device_type}'; choose from {', '.join(sorted(DEVICE_SPECS))}")
    if isinstance(networks, str):
        networks = [networks]
    networks = [n for n in (networks or []) if n != "default"]
    for net in networks:
        validate_network_name(net)
    if len(set(networks)) != len(networks):
        raise TegError("a network is listed more than once")
    specs = DEVICE_SPECS[device_type]

    username = None
    if specs.get("cloud_init"):
        username = invoking_user()[0]
        ssh_key = find_ssh_public_key(ssh_key_path)
        user_data, meta_data = render_cloud_init(name, ssh_key, username, user_data_path)

    with connect() as conn:
        if name in {d.name() for d in conn.listAllDomains(0)}:
            raise TegError(f"a VM named '{name}' already exists")
        existing_nets = network_names(conn)
        for net in networks:
            if net not in existing_nets:
                raise not_found("network", net, existing_nets)
        available = _available_memory_kib(conn)
        if available is not None and available < specs["memory_kib"]:
            raise TegError(
                f"not enough free memory for a {device_type} VM: needs {specs['memory_kib'] // 1024} MiB, "
                f"{available // 1024} MiB available"
            )
        pool = _pool(conn)
        base = _base_image(pool, device_type)
        size = _size_bytes(specs["disk_size"]) if "disk_size" in specs else base.info()[1]

        created = []  # volumes to delete if a later step fails
        try:
            seed_path = None
            if specs.get("cloud_init"):
                with tempfile.TemporaryDirectory() as tmp:
                    iso = Path(tmp) / "seed.iso"
                    build_seed_iso(user_data, meta_data, iso)
                    seed = _create_seed_volume(conn, pool, f"{name}-seed.iso", iso)
                created.append(seed)
                seed_path = seed.path()
            disk = _create_overlay(pool, f"{name}.qcow2", base, size)
            created.append(disk)
            domain_type = "test" if conn.getType().lower() == "test" else "kvm"
            xml = domain_xml(name, device_type, disk.path(), networks, seed_path, username, domain_type)
            dom = conn.defineXML(xml)
            try:
                dom.create()
            except libvirt.libvirtError:
                dom.undefine()
                raise
        except (libvirt.libvirtError, TegError) as e:
            for vol in created:
                with contextlib.suppress(libvirt.libvirtError):
                    vol.delete(0)
            raise TegError(f"failed to create VM {name}: {e}") from e
    return get_vm(name)


# --- lifecycle ------------------------------------------------------------------------------


def start_vm(name):
    with connect() as conn:
        dom = _lookup(conn, name)
        if dom.isActive():
            return {"name": name, "result": "already running"}
        try:
            dom.create()
        except libvirt.libvirtError as e:
            raise TegError(f"failed to start VM {name}: {e}") from e
        return {"name": name, "result": "started"}


def _stop(dom, timeout=SHUTDOWN_TIMEOUT):
    if not dom.isActive():
        return "already stopped"
    dom.shutdown()
    deadline = time.monotonic() + timeout
    while dom.isActive() and time.monotonic() < deadline:
        time.sleep(1)
    if dom.isActive():
        dom.destroy()
        return "forced off"
    return "stopped gracefully"


def stop_vm(name, timeout=SHUTDOWN_TIMEOUT):
    """Graceful shutdown, forced off after `timeout` seconds."""
    with connect() as conn:
        dom = _lookup(conn, name)
        try:
            return {"name": name, "result": _stop(dom, timeout)}
        except libvirt.libvirtError as e:
            raise TegError(f"failed to stop VM {name}: {e}") from e


# --- networks of a VM -----------------------------------------------------------------------


def set_networks(name, networks, restart=False):
    """
    Make the VM's networks `default` followed by `networks`, in that order (guest interface
    order follows it). Existing interfaces keep their MAC address. Changes the persistent
    definition; a running VM picks them up when it restarts (`restart=True` does that now).
    """
    if isinstance(networks, str):
        networks = [networks]
    wanted = [n for n in (networks or []) if n != "default"]
    for net in wanted:
        validate_network_name(net)
    if len(set(wanted)) != len(wanted):
        raise TegError("a network is listed more than once")

    with connect() as conn:
        dom = _lookup(conn, name)
        existing_nets = network_names(conn)
        for net in wanted:
            if net not in existing_nets:
                raise not_found("network", net, existing_nets)
        root = _xml(dom)
        devices = root.find("devices")
        current = devices.findall("interface[@type='network']")
        by_network = {}
        for iface in current:
            by_network.setdefault(iface.find("source").get("network"), []).append(iface)
            devices.remove(iface)
        model = DEVICE_SPECS.get(_teg_meta(root).get("device_type"), {}).get("nic_model")
        if not model:
            models = [i.find("model").get("type") for i in current if i.find("model") is not None]
            model = models[0] if models else "virtio"
        for net in ["default", *wanted]:
            kept = by_network.get(net)
            new = E.interface(E.source(network=net), E.model(type=model), type="network")
            devices.append(kept.pop(0) if kept else new)
        try:
            conn.defineXML(etree.tostring(root, encoding="unicode"))
            dom = conn.lookupByName(name)
            restart_required = bool(dom.isActive())
            if restart and restart_required:
                _stop(dom)
                dom.create()
                restart_required = False
        except libvirt.libvirtError as e:
            raise TegError(f"failed to update networks of VM {name}: {e}") from e
    return {"name": name, "networks": ["default", *wanted], "restart_required": restart_required}


def attach_network(name, network, restart=False):
    validate_network_name(network)
    current = list_networks(name)
    if network in current:
        raise TegError(f"VM '{name}' is already attached to '{network}'")
    return set_networks(name, [*current, network], restart)


def detach_network(name, network, restart=False):
    validate_network_name(network)
    if network == "default":
        raise TegError("the default network can't be detached; it gives the VM its management address")
    current = list_networks(name)
    if network not in current:
        raise TegError(f"VM '{name}' is not attached to '{network}'; it uses {', '.join(current)}")
    current.remove(network)
    return set_networks(name, current, restart)


# --- remove ---------------------------------------------------------------------------------


def _domain_files(root):
    return [s.get("file") for s in root.findall("devices/disk/source") if s.get("file")]


def vm_files_to_remove(conn, name):
    """
    (is_defined, files): the VM's disk and seed files that are safe to delete. Only volumes directly
    in the storage pool directory, never a configured base image or a file another VM uses.
    Also finds teg's <name>.qcow2 / <name>-seed.iso leftovers of an already-undefined VM.
    """
    pool = _pool(conn)
    pool_dir = os.path.realpath(_pool_path(pool))
    is_defined, candidates, in_use_elsewhere = False, [], set()
    for dom in conn.listAllDomains(0):
        files = _domain_files(_xml(dom))
        if dom.name() == name:
            is_defined, candidates = True, files
        else:
            in_use_elsewhere.update(os.path.realpath(f) for f in files)
    candidates += [os.path.join(pool_dir, f"{name}.qcow2"), os.path.join(pool_dir, f"{name}-seed.iso")]
    protected = {os.path.realpath(os.path.join(pool_dir, v)) for v in load_config()["images"].values()}
    protected |= in_use_elsewhere

    files = []
    for path in candidates:
        real = os.path.realpath(path)
        if os.path.dirname(real) != pool_dir or real in protected or real in files:
            continue
        try:
            conn.storageVolLookupByPath(real)
        except libvirt.libvirtError:
            continue  # not a volume in the pool (or already gone)
        files.append(real)
    return is_defined, files


def _undefine(dom):
    """Undefine including NVRAM, managed save and snapshot metadata, where the driver supports it."""
    flags = (
        libvirt.VIR_DOMAIN_UNDEFINE_NVRAM
        | libvirt.VIR_DOMAIN_UNDEFINE_MANAGED_SAVE
        | libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA
    )
    try:
        dom.undefineFlags(flags)
    except libvirt.libvirtError as e:
        if e.get_error_code() != libvirt.VIR_ERR_INVALID_ARG:  # "unsupported flags"
            raise
        dom.undefine()


def preview_remove(name):
    """What remove_vm would do, without doing it: (is_defined, files)."""
    with connect() as conn:
        return vm_files_to_remove(conn, name)


def remove_vm(name, only_teg_managed=False):
    """Force off, undefine, and delete the VM's own volumes (see vm_files_to_remove)."""
    with connect() as conn:
        is_defined, files = vm_files_to_remove(conn, name)
        if not is_defined and not files:
            raise not_found("VM", name, [d.name() for d in conn.listAllDomains(0)])
        if is_defined:
            dom = conn.lookupByName(name)
            if only_teg_managed and not _teg_meta(_xml(dom)):
                raise TegError(
                    f"VM '{name}' was not created by teg (no teg metadata); "
                    "remove it with the teg CLI or virsh"
                )
            try:
                if dom.isActive():
                    dom.destroy()
                _undefine(dom)
            except libvirt.libvirtError as e:
                raise TegError(f"failed to remove VM {name}: {e}") from e
        deleted, errors = [], []
        for path in files:
            try:
                conn.storageVolLookupByPath(path).delete(0)
                deleted.append(path)
            except libvirt.libvirtError as e:
                errors.append(f"{path}: {e}")
        if errors:
            raise TegError(f"VM {name} undefined, but some files were not deleted: {'; '.join(errors)}")
    return {"name": name, "undefined": is_defined, "deleted": deleted}
