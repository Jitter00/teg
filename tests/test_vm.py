"""Static checks on device definitions and the packaged cloud-init template."""

from importlib.resources import files
from string import Template

from teg.config import DEFAULTS
from teg.vm import DEVICE_SPECS


def test_every_device_type_has_a_base_image():
    assert set(DEVICE_SPECS) <= set(DEFAULTS["images"])


def test_device_specs_are_complete():
    for name, spec in DEVICE_SPECS.items():
        for key in ("memory_kib", "vcpus", "nic_model"):
            assert key in spec, f"{name} is missing {key}"


def test_cloud_init_template_is_packaged():
    # Catches packaging mistakes: create_vm breaks for cloud-init types without it.
    template = files("teg") / "cloud-init" / "user-data"
    assert template.is_file()
    assert template.read_text().startswith("#cloud-config")


def test_cloud_init_template_renders_all_placeholders():
    template = (files("teg") / "cloud-init" / "user-data").read_text()
    rendered = Template(template).substitute(hostname="vm1", username="alice", ssh_key="ssh-ed25519 AAAA")
    assert "hostname: vm1" in rendered
    assert "name: alice" in rendered
    assert "ssh-ed25519 AAAA" in rendered
