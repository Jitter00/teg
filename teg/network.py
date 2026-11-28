"""Lab networks: libvirt's `default` NAT network and teg's isolated point-to-point networks (p2p_<n>)."""

import libvirt
from lxml import etree
from lxml.builder import E

from teg.connection import connect
from teg.errors import TegError, not_found
from teg.validation import validate_network_name

P2P_PREFIX = "p2p_"


def _bridge_name(net):
    bridge = etree.fromstring(net.XMLDesc(0)).find("bridge")
    return bridge.get("name") if bridge is not None else None


def _next_free(used, fmt, start):
    i = start
    while fmt.format(i) in used:
        i += 1
    return fmt.format(i)


def _attached_vms(conn):
    """Map network name -> sorted names of VMs (persistent config) with an interface on it."""
    attached = {}
    for dom in conn.listAllDomains(0):
        flags = libvirt.VIR_DOMAIN_XML_INACTIVE if dom.isPersistent() else 0
        root = etree.fromstring(dom.XMLDesc(flags))
        for source in root.findall("devices/interface[@type='network']/source"):
            attached.setdefault(source.get("network"), set()).add(dom.name())
    return {net: sorted(vms) for net, vms in attached.items()}


def is_lab_network(name):
    return name == "default" or name.startswith(P2P_PREFIX)


def list_lab_networks():
    """The default network and all p2p networks, with their bridge and the VMs attached to them."""
    with connect() as conn:
        attached = _attached_vms(conn)
        nets = [n for n in conn.listAllNetworks(0) if is_lab_network(n.name())]
        return [
            {
                "name": net.name(),
                "bridge": _bridge_name(net),
                "active": bool(net.isActive()),
                "autostart": bool(net.autostart()),
                "vms": attached.get(net.name(), []),
            }
            for net in sorted(nets, key=lambda n: _sort_key(n.name()))
        ]


def _sort_key(name):
    if name.startswith(P2P_PREFIX) and name[len(P2P_PREFIX) :].isdigit():
        return (1, int(name[len(P2P_PREFIX) :]))
    return (0, 0) if name == "default" else (2, name)


def network_names(conn):
    return [n.name() for n in conn.listAllNetworks(0)]


def create_p2p_networks(count=1, reuse=False):
    """
    Return `count` p2p networks as [{"name", "bridge", "reused"}], creating them isolated and
    autostarted. With `reuse`, p2p networks that no VM uses are handed out first (lowest number
    first, started if inactive) and only the shortfall is created.
    """
    if not isinstance(count, int) or not 1 <= count <= 32:
        raise TegError("count must be between 1 and 32")
    result = []
    with connect() as conn:
        if reuse:
            attached = _attached_vms(conn)
            free = [
                n
                for n in conn.listAllNetworks(0)
                if n.name().startswith(P2P_PREFIX) and not attached.get(n.name())
            ]
            for net in sorted(free, key=lambda n: _sort_key(n.name()))[:count]:
                try:
                    if not net.isActive():
                        net.create()
                    if not net.autostart():
                        net.setAutostart(1)
                except libvirt.libvirtError as e:
                    raise TegError(f"failed to start network {net.name()}: {e}") from e
                result.append({"name": net.name(), "bridge": _bridge_name(net), "reused": True})
        while len(result) < count:
            nets = conn.listAllNetworks(0)
            name = _next_free({n.name() for n in nets}, P2P_PREFIX + "{}", 1)
            bridge = _next_free({_bridge_name(n) for n in nets}, "virbr{}", 0)
            xml = etree.tostring(
                E.network(E.name(name), E.bridge(name=bridge, stp="on", delay="0")), encoding="unicode"
            )
            try:
                net = conn.networkDefineXML(xml)
                net.create()
                net.setAutostart(1)
            except libvirt.libvirtError as e:
                raise TegError(f"failed to create network {name}: {e}") from e
            result.append({"name": name, "bridge": bridge, "reused": False})
    return result


def remove_p2p_network(name):
    """Stop and undefine a p2p network. Refuses while any VM is still attached to it."""
    validate_network_name(name)
    if not name.startswith(P2P_PREFIX):
        raise TegError(f"only teg's p2p networks can be removed, not '{name}'")
    with connect() as conn:
        try:
            net = conn.networkLookupByName(name)
        except libvirt.libvirtError:
            raise not_found("network", name, network_names(conn)) from None
        vms = _attached_vms(conn).get(name, [])
        if vms:
            raise TegError(f"network '{name}' is still used by: {', '.join(vms)}; detach it first")
        try:
            if net.isActive():
                net.destroy()
            net.undefine()
        except libvirt.libvirtError as e:
            raise TegError(f"failed to remove network {name}: {e}") from e
    return {"name": name, "removed": True}
