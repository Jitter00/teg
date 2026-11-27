import libvirt
import sys
from lxml import etree
from lxml.builder import E

# teg catches libvirtError and prints its own messages; stop libvirt from
# also dumping every error (e.g. "Domain not found") straight to stderr.
libvirt.registerErrorHandler(lambda _ctx, _err: None, None)


def get_next_available_bridge(conn):
    # Get all active networks
    networks = conn.listAllNetworks()
    
    # Extract bridge names from active networks
    used_bridges = set()
    for network in networks:
        xml = network.XMLDesc()
        root = etree.fromstring(xml)
        bridge = root.find('bridge')
        if bridge is not None and 'name' in bridge.attrib:
            used_bridges.add(bridge.attrib['name'])
    
    # Find the next available bridge name
    i = 0
    while True:
        bridge_name = f"virbr{i}"
        if bridge_name not in used_bridges:
            return bridge_name
        i += 1


def get_next_available_network_name(conn):
    networks = conn.listAllNetworks(libvirt.VIR_CONNECT_LIST_NETWORKS_ACTIVE)
    used_names = set()
    for network in networks:
        name = network.name()
        if name.startswith("p2p_"):
            used_names.add(name)
    
    i = 1
    while True:
        network_name = f"p2p_{i}"
        if network_name not in used_names:
            return network_name
        i += 1


def qemu_connect():
    conn = libvirt.open('qemu:///system')
    if conn is None:
        print('Failed to open connection to qemu:///system', file=sys.stderr)
        exit(1)
    return conn


def create_p2p_network():
    conn = qemu_connect()
    next_bridge = get_next_available_bridge(conn)
    next_network_name = get_next_available_network_name(conn)
    # Define the network using lxml.builder
    network = E.network(
        E.name(next_network_name),
        E.bridge(name=next_bridge, stp="on", delay="0"),
    )
    # Convert the network object to an XML string
    network_xml = etree.tostring(network, pretty_print=True, encoding="unicode")

    # Define the network
    network = conn.networkDefineXML(network_xml)
    if network is None:
        print('Failed to define network', file=sys.stderr)
        exit(1)

    # Create the network
    if network.create() < 0:
        print('Failed to create network', file=sys.stderr)
        exit(1)

    # Set the network to autostart
    if network.setAutostart(1) < 0:
        print('Failed to set network to autostart', file=sys.stderr)
        exit(1)


    print(f"Network defined, set to autostart and started successfully")
    conn.close()
    return next_network_name