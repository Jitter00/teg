"""VM lifecycle against libvirt's test driver (see conftest.lab)."""

import pytest
from conftest import volume_names
from lxml import etree

from teg import network, vm
from teg.errors import TegError

BASE_IMAGES = ["default_srx.qcow2", "default_switch.qcow2", "default_ubuntu24.qcow2"]


def test_create_vm_builds_overlay_and_definition(lab):
    network.create_p2p_networks(2)
    info = vm.create_vm("srx1", "srx", ["p2p_1", "p2p_2"])

    assert info["state"] == "running"
    assert info["device_type"] == "srx"
    assert info["managed_by_teg"] is True
    assert [i["network"] for i in info["interfaces"]] == ["default", "p2p_1", "p2p_2"]
    assert {i["model"] for i in info["interfaces"]} == {"virtio"}
    assert volume_names(lab) == sorted([*BASE_IMAGES, "srx1.qcow2"])

    vol = lab.storagePoolLookupByName("default-pool").storageVolLookupByName("srx1.qcow2")
    backing = etree.fromstring(vol.XMLDesc(0)).findtext("backingStore/path")
    assert backing.endswith("default_srx.qcow2")


def test_cloud_init_vm_gets_seed_volume_and_login_hint(lab, monkeypatch):
    info = vm.create_vm("u1", "ubuntu24")
    assert "u1-seed.iso" in volume_names(lab)
    root = etree.fromstring(lab.lookupByName("u1").XMLDesc(0))
    assert root.find("devices/disk[@device='cdrom']/source").get("file").endswith("u1-seed.iso")
    assert "ssh" not in info  # no address yet

    mac = info["interfaces"][0]["mac"]
    monkeypatch.setattr(vm, "_addresses", lambda dom: {mac: ["192.168.122.50", "fe80::1"]})
    assert vm.get_vm("u1")["ssh"] == "ssh alice@192.168.122.50"


def test_create_vm_refusals_change_nothing(lab, monkeypatch):
    before = volume_names(lab)
    vm.create_vm("srx1", "srx")
    with pytest.raises(TegError, match="already exists"):
        vm.create_vm("srx1", "srx")
    with pytest.raises(TegError, match="did you mean 'p2p_1'"):
        network.create_p2p_networks(1)
        vm.create_vm("srx2", "srx", ["p2p_11"])
    with pytest.raises(TegError, match="fortios.qcow2.*not in storage pool"):
        vm.create_vm("fw1", "fortios")
    with pytest.raises(TegError, match="unknown device type"):
        vm.create_vm("x1", "cisco")
    monkeypatch.setattr(vm, "_available_memory_kib", lambda conn: 1024 * 1024)
    with pytest.raises(TegError, match="not enough free memory.*16384 MiB"):
        vm.create_vm("vmx1", "switch")
    assert volume_names(lab) == sorted([*before, "srx1.qcow2"])
    assert [v["name"] for v in vm.list_vms()] == ["srx1", "test"]


def test_create_vm_rolls_back_on_failure(lab, monkeypatch):
    monkeypatch.setattr(vm, "domain_xml", lambda *a, **k: "<domain>broken</domain>")
    with pytest.raises(TegError, match="failed to create VM u1"):
        vm.create_vm("u1", "ubuntu24")
    assert volume_names(lab) == BASE_IMAGES


def test_fortios_uses_e1000(lab):
    lab.storagePoolLookupByName("default-pool").createXML(
        "<volume><name>fortios.qcow2</name><capacity unit='G'>1</capacity>"
        "<target><format type='qcow2'/></target></volume>",
        0,
    )
    network.create_p2p_networks(1)
    vm.create_vm("fw1", "fortios")
    result = vm.attach_network("fw1", "p2p_1")
    assert result["networks"] == ["default", "p2p_1"]
    assert {i["model"] for i in vm.get_vm("fw1")["interfaces"]} == {"e1000"}


def test_start_stop(lab):
    vm.create_vm("srx1", "srx")
    assert vm.start_vm("srx1")["result"] == "already running"
    assert vm.stop_vm("srx1")["result"] in ("stopped gracefully", "forced off")
    assert vm.stop_vm("srx1")["result"] == "already stopped"
    assert vm.get_vm("srx1")["state"] == "shut off"
    assert vm.start_vm("srx1")["result"] == "started"
    with pytest.raises(TegError, match="did you mean 'srx1'"):
        vm.start_vm("srx2")


def test_networks_keep_order_and_macs(lab):
    network.create_p2p_networks(3)
    vm.create_vm("srx1", "srx", ["p2p_1"])
    mac_p2p1 = vm.get_vm("srx1")["interfaces"][1]["mac"]

    result = vm.attach_network("srx1", "p2p_3")
    assert result == {"name": "srx1", "networks": ["default", "p2p_1", "p2p_3"], "restart_required": True}
    assert vm.list_networks("srx1") == ["default", "p2p_1", "p2p_3"]

    vm.set_networks("srx1", ["p2p_2", "p2p_1"], restart=True)
    ifaces = vm.get_vm("srx1")["interfaces"]
    assert [i["network"] for i in ifaces] == ["default", "p2p_2", "p2p_1"]
    assert ifaces[2]["mac"] == mac_p2p1  # kept interface keeps its MAC

    assert vm.detach_network("srx1", "p2p_2")["networks"] == ["default", "p2p_1"]
    with pytest.raises(TegError, match="already attached"):
        vm.attach_network("srx1", "p2p_1")
    with pytest.raises(TegError, match="not attached"):
        vm.detach_network("srx1", "p2p_3")
    with pytest.raises(TegError, match="default network can't be detached"):
        vm.detach_network("srx1", "default")


def test_remove_vm_deletes_only_its_own_volumes(lab):
    vm.create_vm("u1", "ubuntu24")
    vm.create_vm("srx1", "srx")
    result = vm.remove_vm("u1")
    assert result["undefined"] is True
    assert sorted(p.rsplit("/", 1)[1] for p in result["deleted"]) == ["u1-seed.iso", "u1.qcow2"]
    assert volume_names(lab) == sorted([*BASE_IMAGES, "srx1.qcow2"])
    with pytest.raises(TegError, match="not found"):
        vm.remove_vm("u1")


def test_remove_vm_can_be_limited_to_teg_vms(lab):
    with pytest.raises(TegError, match="not created by teg"):
        vm.remove_vm("test", only_teg_managed=True)
    assert "test" in [v["name"] for v in vm.list_vms()]


def test_list_vms_marks_foreign_vms(lab):
    vm.create_vm("srx1", "srx")
    rows = {v["name"]: v for v in vm.list_vms()}
    assert rows["srx1"]["managed_by_teg"] and rows["srx1"]["device_type"] == "srx"
    assert not rows["test"]["managed_by_teg"] and rows["test"]["device_type"] is None


def test_list_device_types_reports_missing_images(lab):
    present = {d["device_type"]: d["base_image_present"] for d in vm.list_device_types()}
    assert present == {"fortios": False, "srx": True, "switch": True, "ubuntu24": True}


def test_domain_xml_records_teg_metadata():
    xml = vm.domain_xml("srx1", "srx", "/pool/srx1.qcow2", ["p2p_1"])
    root = etree.fromstring(xml)
    assert root.get("type") == "kvm"
    assert vm._teg_meta(root) == {"device_type": "srx"}
    assert [s.get("network") for s in root.findall("devices/interface/source")] == ["default", "p2p_1"]
