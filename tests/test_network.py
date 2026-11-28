"""p2p lab networks against libvirt's test driver."""

import pytest

from teg import network, vm
from teg.errors import TegError


def test_create_several_networks(lab):
    created = network.create_p2p_networks(2)
    assert [n["name"] for n in created] == ["p2p_1", "p2p_2"]
    bridges = [n["bridge"] for n in created]
    assert len(set(bridges)) == 2 and "virbr0" not in bridges  # virbr0 belongs to `default`
    nets = {n["name"]: n for n in network.list_lab_networks()}
    assert nets["p2p_1"]["active"] and nets["p2p_1"]["autostart"]


def test_names_reuse_gaps(lab):
    network.create_p2p_networks(3)
    network.remove_p2p_network("p2p_2")
    assert network.create_p2p_networks(1)[0]["name"] == "p2p_2"


def test_reuse_hands_out_unused_networks_first(lab):
    network.create_p2p_networks(3)
    vm.create_vm("srx1", "srx", ["p2p_1"])
    conn_net = lab.networkLookupByName("p2p_3")
    conn_net.destroy()  # an inactive free network is started again
    got = network.create_p2p_networks(3, reuse=True)
    assert [(n["name"], n["reused"]) for n in got] == [("p2p_2", True), ("p2p_3", True), ("p2p_4", False)]
    assert all(n["active"] for n in network.list_lab_networks())
    # Without reuse, always new ones.
    assert network.create_p2p_networks(1)[0] == {"name": "p2p_5", "bridge": "virbr5", "reused": False}


def test_count_is_bounded(lab):
    with pytest.raises(TegError):
        network.create_p2p_networks(0)
    with pytest.raises(TegError):
        network.create_p2p_networks(33)


def test_remove_refuses_used_and_non_p2p_networks(lab):
    network.create_p2p_networks(1)
    vm.create_vm("srx1", "srx", ["p2p_1"])
    assert network.list_lab_networks()[1]["vms"] == ["srx1"]
    with pytest.raises(TegError, match="still used by: srx1"):
        network.remove_p2p_network("p2p_1")
    with pytest.raises(TegError, match="only teg's p2p networks"):
        network.remove_p2p_network("default")
    with pytest.raises(TegError, match="not found"):
        network.remove_p2p_network("p2p_9")
    vm.detach_network("srx1", "p2p_1")
    assert network.remove_p2p_network("p2p_1") == {"name": "p2p_1", "removed": True}
