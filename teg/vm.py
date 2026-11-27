import getpass
import os
import pwd
import subprocess
import sys
import tempfile
from string import Template

import libvirt
from lxml import etree
from lxml.builder import E

from teg.network import qemu_connect
from teg.validation import (
    validate_network_name,
    validate_ssh_public_key,
    validate_username,
    validate_vm_name,
)

# Replace a single default image path with a dictionary mapping device types to their images
DEFAULT_IMAGES = {
    "srx": "/var/lib/libvirt/images/default_srx.qcow2",
    "switch": "/var/lib/libvirt/images/default_switch.qcow2",
    "fortios": "/var/lib/libvirt/images/fortios.qcow2",
    "ubuntu24": "/var/lib/libvirt/images/default_ubuntu24.qcow2",
    "default": "/var/lib/libvirt/images/default_srx.qcow2",
}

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

IMAGES_DIR = "/var/lib/libvirt/images"
CLOUD_INIT_TEMPLATE = os.path.join(os.path.dirname(__file__), "cloud-init", "user-data")
SSH_PUBLIC_KEY_CANDIDATES = (".ssh/id_ed25519.pub", ".ssh/id_rsa.pub")


def invoking_user():
    """
    Return (username, home_dir) of the real user, even when run via sudo.
    """
    username = os.environ.get("SUDO_USER") or getpass.getuser()
    try:
        home = pwd.getpwnam(username).pw_dir
    except KeyError:
        home = os.path.expanduser("~")
    return username, home


# Update image selection logic
def get_image_path(device_type=None):
    """
    Returns the appropriate qcow2 image path based on device type
    """
    if device_type and device_type in DEFAULT_IMAGES:
        return DEFAULT_IMAGES[device_type]
    return DEFAULT_IMAGES["default"]


def create_qcow2_snapshot(vm_name, image_path, size=None):
    base_image = image_path
    new_image = f"/var/lib/libvirt/images/{vm_name}.qcow2"

    if not os.path.exists(base_image):
        print(f"Base image {base_image} does not exist.", file=sys.stderr)
        return False

    command = ["qemu-img", "create", "-f", "qcow2", "-b", base_image, "-F", "qcow2", new_image]
    if size:
        command.append(size)

    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
        print(f"Successfully created qcow2 snapshot: {new_image}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"Failed to create qcow2 snapshot: {e.stderr}", file=sys.stderr)
        return False


def find_ssh_public_key(path=None):
    """
    Return the contents of an SSH public key.

    Uses `path` if given, otherwise the first existing default key
    (~/.ssh/id_ed25519.pub, ~/.ssh/id_rsa.pub) of the invoking user
    (the SUDO_USER when run via sudo). Returns None if not found.
    """
    if path:
        candidates = [os.path.expanduser(path)]
    else:
        home = invoking_user()[1]
        candidates = [os.path.join(home, c) for c in SSH_PUBLIC_KEY_CANDIDATES]
    for key_path in candidates:
        if os.path.isfile(key_path):
            with open(key_path) as f:
                key = f.read().strip()
            if key:
                return key
    print(
        f"No SSH public key found (looked in: {', '.join(candidates)}). Pass one with --ssh-key.",
        file=sys.stderr,
    )
    return None


def create_cloud_init_seed(vm_name, ssh_key, username=None, user_data_path=None):
    """
    Build a NoCloud cloud-init seed ISO for the VM.

    Returns the path of the ISO, or None on failure.
    """
    username = username or invoking_user()[0]
    try:
        validate_vm_name(vm_name)
        validate_username(username)
        validate_ssh_public_key(ssh_key)
    except ValueError as e:
        print(e, file=sys.stderr)
        return None

    template_path = user_data_path or CLOUD_INIT_TEMPLATE
    if not os.path.isfile(template_path):
        print(f"cloud-init user-data file {template_path} does not exist.", file=sys.stderr)
        return None

    with open(template_path) as f:
        user_data = Template(f.read()).safe_substitute(
            hostname=vm_name,
            username=username,
            ssh_key=ssh_key,
        )
    meta_data = f"instance-id: {vm_name}\nlocal-hostname: {vm_name}\n"
    seed_iso = f"/var/lib/libvirt/images/{vm_name}-seed.iso"

    with tempfile.TemporaryDirectory() as tmpdir:
        for name, content in (("user-data", user_data), ("meta-data", meta_data)):
            with open(os.path.join(tmpdir, name), "w") as f:
                f.write(content)
        command = [
            "genisoimage",
            "-output",
            seed_iso,
            "-volid",
            "cidata",
            "-joliet",
            "-rock",
            "user-data",
            "meta-data",
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, cwd=tmpdir)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            print(f"Failed to create cloud-init seed ISO: {getattr(e, 'stderr', e)}", file=sys.stderr)
            return None

    print(f"Successfully created cloud-init seed ISO: {seed_iso}")
    return seed_iso


def install_vm(vm_name, qcow_disk_path, device_type, network_bridges=None, seed_iso_path=None):
    conn = qemu_connect()

    specs = DEVICE_SPECS.get(device_type, DEVICE_SPECS["srx"])
    memory_kib = specs["memory_kib"]
    nic_model = specs["nic_model"]

    # Define the VM using lxml.builder
    devices = E.devices(
        E.emulator("/usr/bin/qemu-system-x86_64"),
        E.disk(
            E.driver(name="qemu", type="qcow2"),
            E.source(file=qcow_disk_path),
            E.target(dev="vda", bus=specs.get("disk_bus", "ide")),
            type="file",
            device="disk",
        ),
        E.interface(E.source(network="default"), E.model(type=nic_model), type="network"),
        E.console(type="pty", target_type="serial"),
    )

    if seed_iso_path:
        devices.append(
            E.disk(
                E.driver(name="qemu", type="raw"),
                E.source(file=seed_iso_path),
                E.target(dev="hdc", bus="ide"),
                E.readonly(),
                type="file",
                device="cdrom",
            )
        )

    # Add additional network interfaces if provided
    if network_bridges:
        if isinstance(network_bridges, str):
            network_bridges = [network_bridges]
        for bridge in network_bridges:
            devices.append(E.interface(E.source(network=bridge), E.model(type=nic_model), type="network"))

    domain = E.domain(
        E.name(vm_name),
        E.memory(str(memory_kib), unit="KiB"),
        # E.currentMemory(str(memory_kib), unit='KiB'),
        E.vcpu(str(specs["vcpus"]), placement="static"),
        E.os(E.type("hvm", arch="x86_64", machine="pc-i440fx-jammy"), E.boot(dev="hd")),
        E.features(E.acpi(), E.apic(), E.vmport(state="off")),
        E.cpu(mode="host-passthrough"),
        E.clock(offset="utc"),
        devices,
        type="kvm",
    )

    # Convert the domain object to an XML string
    domain_xml = etree.tostring(domain, pretty_print=True, encoding="unicode")

    # Define and create the VM
    dom = conn.defineXML(domain_xml)
    if dom is None:
        print(f"Failed to define VM {vm_name}", file=sys.stderr)
        return False

    if dom.create() < 0:
        print(f"Failed to create VM {vm_name}", file=sys.stderr)
        return False

    print(f"VM {vm_name} installed and started successfully")
    conn.close()
    return True


def list_vm_names(flags=0):
    """
    Return sorted VM names matching the given libvirt list flags.

    Args:
        flags: libvirt VIR_CONNECT_LIST_DOMAINS_* bitmask

    Returns:
        list: VM names, or an empty list if libvirt is unavailable
    """
    try:
        conn = qemu_connect()
    except libvirt.libvirtError:
        return []
    try:
        domains = conn.listAllDomains(flags)
        return sorted(dom.name() for dom in domains)
    except libvirt.libvirtError:
        return []
    finally:
        conn.close()


def list_stopped_vm_names():
    """Return names of VMs that are not currently running."""
    return list_vm_names(libvirt.VIR_CONNECT_LIST_DOMAINS_INACTIVE)


def list_active_vm_names():
    """Return names of VMs that are running, paused, or otherwise active."""
    return list_vm_names(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE)


def start_vm(*vm_names):
    if not vm_names:
        print("No VM names provided", file=sys.stderr)
        return False

    conn = qemu_connect()
    all_successful = True

    for vm_name in vm_names:
        try:
            dom = conn.lookupByName(vm_name)
            if dom.isActive():
                print(f"VM {vm_name} is already running")
            else:
                dom.create()
                print(f"VM {vm_name} started successfully")
        except libvirt.libvirtError as e:
            print(f"Failed to start VM {vm_name}: {e}", file=sys.stderr)
            all_successful = False

    conn.close()
    return all_successful


def create_vm(vm_name, device_type="srx", network_bridges=None, ssh_key_path=None, user_data_path=None):
    # The name ends up in a file path written as root and in cloud-init YAML: check it first.
    if isinstance(network_bridges, str):
        network_bridges = [network_bridges]
    try:
        validate_vm_name(vm_name)
        for net in network_bridges or []:
            validate_network_name(net)
    except ValueError as e:
        print(e, file=sys.stderr)
        return False

    base_image_path = get_image_path(device_type)
    snapshot_path = f"/var/lib/libvirt/images/{vm_name}.qcow2"
    specs = DEVICE_SPECS.get(device_type, DEVICE_SPECS["srx"])

    if not has_images_write_access("create_vm"):
        return False

    seed_iso_path = None
    username = invoking_user()[0]
    if specs.get("cloud_init"):
        ssh_key = find_ssh_public_key(ssh_key_path)
        if not ssh_key:
            return False
        seed_iso_path = create_cloud_init_seed(
            vm_name, ssh_key, username=username, user_data_path=user_data_path
        )
        if not seed_iso_path:
            return False

    if not create_qcow2_snapshot(vm_name, base_image_path, specs.get("disk_size")):
        print(f"Failed to create qcow2 snapshot for VM {vm_name}", file=sys.stderr)
        return False

    if not install_vm(vm_name, snapshot_path, device_type, network_bridges, seed_iso_path):
        return False
    start_vm(vm_name)
    print(f"VM {vm_name} created and started successfully")
    if seed_iso_path:
        print(
            f"Once cloud-init finishes, get the IP with `virsh domifaddr {vm_name}` "
            f"and connect with `ssh {username}@<ip>`"
        )
    return True


def list_networks(vm_name):
    """
    List all networks attached to a VM.

    Args:
        vm_name (str): Name of the VM to query

    Returns:
        list: List of network names, or None if VM not found
    """
    conn = qemu_connect()
    try:
        dom = conn.lookupByName(vm_name)
        xml = dom.XMLDesc(0)
        root = etree.fromstring(xml)

        networks = []
        for interface in root.xpath("//devices/interface[@type='network']"):
            source = interface.find("source")
            if source is not None:
                network = source.get("network")
                if network:
                    networks.append(network)

        conn.close()
        return networks

    except libvirt.libvirtError as e:
        print(f"Failed to get networks for VM {vm_name}: {e}", file=sys.stderr)
        conn.close()
        return None


def update_networks(vm_name, networks):
    """
    Update a VM's network interfaces to match the provided list.
    The default network will always be present.

    Args:
        vm_name (str): Name of the VM to update
        networks (list): List of network names to connect to the VM

    Returns:
        bool: True if successful, False otherwise
    """
    try:
        for net in networks or []:
            validate_network_name(net)
    except ValueError as e:
        print(e, file=sys.stderr)
        return False

    conn = qemu_connect()

    try:
        # Look up the VM
        dom = conn.lookupByName(vm_name)

        # Get the current XML configuration
        xml = dom.XMLDesc(0)
        root = etree.fromstring(xml)

        # Find all existing network interfaces
        interfaces = root.xpath("//devices/interface[@type='network']")

        # Keep track of the default network interface
        default_interface = None
        for interface in interfaces:
            source = interface.find("source")
            if source is not None and source.get("network") == "default":
                default_interface = interface
                break

        # Remove all network interfaces from the XML
        devices = root.find("devices")
        for interface in interfaces:
            devices.remove(interface)

        # Add back the default network interface if it existed
        if default_interface is not None:
            devices.append(default_interface)
        else:
            # Create a default network interface if it didn't exist
            default_interface = E.interface(
                E.source(network="default"), E.model(type="virtio"), type="network"
            )
            devices.append(default_interface)

        # Add the requested networks
        if networks:
            for network in networks:
                if network != "default":  # Skip default as it's already added
                    new_interface = E.interface(
                        E.source(network=network), E.model(type="virtio"), type="network"
                    )
                    devices.append(new_interface)

        # Convert the updated XML back to a string
        new_xml = etree.tostring(root, pretty_print=True, encoding="unicode")

        # Check if VM is running
        was_running = dom.isActive()

        # If the VM is running, we need to shut it down to update the configuration
        if was_running:
            dom.shutdown()
            # Wait for VM to shut down
            import time

            timeout = 60  # seconds
            start_time = time.time()
            while dom.isActive() and (time.time() - start_time) < timeout:
                time.sleep(1)

            if dom.isActive():
                dom.destroy()  # Force shutdown if graceful shutdown didn't work

        # Undefine the VM and redefine it with the new configuration
        dom.undefine()
        dom = conn.defineXML(new_xml)

        # Start the VM if it was running before
        if was_running:
            dom.create()

        print(f"Successfully updated networks for VM {vm_name}")
        conn.close()
        return True

    except libvirt.libvirtError as e:
        print(f"Failed to update networks for VM {vm_name}: {e}", file=sys.stderr)
        conn.close()
        return False


def stop_vm(*vm_names):
    """
    Stop one or more VMs gracefully. If graceful shutdown fails, force shutdown is attempted.
    If no VMs are specified, all running VMs will be stopped.

    Args:
        *vm_names: Variable number of VM names to stop

    Returns:
        bool: True if all VMs were stopped successfully, False otherwise
    """
    conn = qemu_connect()
    all_successful = True

    try:
        if not vm_names:
            # Get all running domains
            domains = conn.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_RUNNING)
            if not domains:
                print("No running VMs found")
                return True

            for dom in domains:
                vm_name = dom.name()
                try:
                    # Try graceful shutdown first
                    dom.shutdown()

                    # Wait for VM to shut down (max 60 seconds)
                    import time

                    timeout = 60
                    start_time = time.time()
                    while dom.isActive() and (time.time() - start_time) < timeout:
                        time.sleep(1)

                    # If VM is still running after timeout, force shutdown
                    if dom.isActive():
                        dom.destroy()
                        print(f"VM {vm_name} was forcefully stopped")
                    else:
                        print(f"VM {vm_name} was gracefully stopped")

                except libvirt.libvirtError as e:
                    print(f"Failed to stop VM {vm_name}: {e}", file=sys.stderr)
                    all_successful = False
        else:
            for vm_name in vm_names:
                try:
                    dom = conn.lookupByName(vm_name)
                    if not dom.isActive():
                        print(f"VM {vm_name} is already stopped")
                        continue

                    # Try graceful shutdown first
                    dom.shutdown()

                    # Wait for VM to shut down (max 60 seconds)
                    import time

                    timeout = 60
                    start_time = time.time()
                    while dom.isActive() and (time.time() - start_time) < timeout:
                        time.sleep(1)

                    # If VM is still running after timeout, force shutdown
                    if dom.isActive():
                        dom.destroy()
                        print(f"VM {vm_name} was forcefully stopped")
                    else:
                        print(f"VM {vm_name} was gracefully stopped")

                except libvirt.libvirtError as e:
                    print(f"Failed to stop VM {vm_name}: {e}", file=sys.stderr)
                    all_successful = False

    finally:
        conn.close()

    return all_successful


def has_images_write_access(command):
    """Return True if IMAGES_DIR is writable, else print a sudo hint."""
    if os.access(IMAGES_DIR, os.W_OK):
        return True
    print(f"No write access to {IMAGES_DIR}; run with sudo (e.g. `sudo teg {command} ...`).", file=sys.stderr)
    return False


def _domain_files(dom):
    root = etree.fromstring(dom.XMLDesc(0))
    return [src.get("file") for src in root.xpath("//devices/disk[@type='file']/source") if src.get("file")]


def vm_files_to_remove(vm_name, conn=None):
    """
    Find the disk/ISO files belonging to a VM that are safe to delete.

    Collects every file-backed disk/cdrom from the VM's definition (if it is
    still defined) plus the teg naming convention (<name>.qcow2,
    <name>-seed.iso), so leftovers of an already-undefined VM are found too.
    Only files inside IMAGES_DIR are returned; shared base images and files
    used by any other defined VM are never included.

    Returns:
        tuple: (is_defined, files)
    """
    own_conn = conn is None
    if own_conn:
        conn = qemu_connect()
    try:
        is_defined = False
        candidates = []
        in_use_elsewhere = set()
        for dom in conn.listAllDomains(0):
            if dom.name() == vm_name:
                is_defined = True
                candidates = _domain_files(dom)
            else:
                in_use_elsewhere.update(os.path.realpath(f) for f in _domain_files(dom))
    finally:
        if own_conn:
            conn.close()

    candidates += [
        os.path.join(IMAGES_DIR, f"{vm_name}.qcow2"),
        os.path.join(IMAGES_DIR, f"{vm_name}-seed.iso"),
    ]
    images_dir = os.path.realpath(IMAGES_DIR)
    protected = {os.path.realpath(p) for p in DEFAULT_IMAGES.values()} | in_use_elsewhere

    files = []
    for path in candidates:
        real = os.path.realpath(path)
        if (
            os.path.dirname(real) == images_dir
            and real not in protected
            and real not in files
            and os.path.exists(real)
        ):
            files.append(real)
    return is_defined, files


def remove_vm(*vm_names):
    """
    Remove one or more VMs: force-stop if running, undefine, and delete
    their disk/seed files (see vm_files_to_remove). If a VM is no longer
    defined, any leftover files are still cleaned up.

    Returns:
        bool: True if all VMs were removed successfully, False otherwise
    """
    if not vm_names:
        print("No VM names provided", file=sys.stderr)
        return False
    # Check before touching anything, so a missing sudo never leaves
    # an undefined VM with orphaned files behind.
    if not has_images_write_access("remove_vm"):
        return False

    conn = qemu_connect()
    all_successful = True
    try:
        for vm_name in vm_names:
            is_defined, files = vm_files_to_remove(vm_name, conn)
            if not is_defined and not files:
                print(f"VM {vm_name} not found", file=sys.stderr)
                all_successful = False
                continue
            if is_defined:
                try:
                    dom = conn.lookupByName(vm_name)
                    if dom.isActive():
                        dom.destroy()
                        print(f"VM {vm_name} stopped")
                    flags = (
                        libvirt.VIR_DOMAIN_UNDEFINE_NVRAM
                        | libvirt.VIR_DOMAIN_UNDEFINE_MANAGED_SAVE
                        | libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA
                    )
                    dom.undefineFlags(flags)
                    print(f"VM {vm_name} undefined")
                except libvirt.libvirtError as e:
                    print(f"Failed to remove VM {vm_name}: {e}", file=sys.stderr)
                    all_successful = False
                    continue
            else:
                print(f"VM {vm_name} is not defined; cleaning up leftover files")

            for path in files:
                try:
                    os.remove(path)
                    print(f"Deleted {path}")
                except OSError as e:
                    print(f"Failed to delete {path}: {e}", file=sys.stderr)
                    all_successful = False
    finally:
        conn.close()
    return all_successful
