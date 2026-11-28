"""Name and value validation: what may go into file paths, libvirt XML and cloud-init YAML."""

import pytest

from teg import vm
from teg.validation import (
    validate_network_name,
    validate_ssh_public_key,
    validate_username,
    validate_vm_name,
)

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExampleExample user@host"


@pytest.mark.parametrize("name", ["u1", "vsrx7", "fortigate1", "ubuntu24-1", "A", "a" * 63])
def test_valid_vm_names(name):
    assert validate_vm_name(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "../../etc/cron.d/x",  # path traversal
        "a/b",
        "/abs",
        "..",
        "vm\nruncmd: [rm, -rf, /]",  # YAML injection via newline
        "vm: x",
        "-rf",  # looks like an option to qemu-img/virsh
        "vm-",
        "has space",
        "under_score",  # not valid in a hostname
        "dotted.name",
        "a" * 64,
        None,
    ],
)
def test_invalid_vm_names(name):
    with pytest.raises(ValueError):
        validate_vm_name(name)


@pytest.mark.parametrize("name", ["default", "p2p_1", "p2p_42"])
def test_valid_networks(name):
    assert validate_network_name(name) == name


@pytest.mark.parametrize("name", ["br0", "eth0", "p2p_", "p2p_x", "p2p_1; rm", "virbr0", "", None])
def test_invalid_networks(name):
    with pytest.raises(ValueError):
        validate_network_name(name)


def test_valid_ssh_key():
    assert validate_ssh_public_key(KEY) == KEY


@pytest.mark.parametrize(
    "key",
    [
        "",
        "not a key",
        KEY + "\nruncmd: [reboot]",  # second line would become YAML
        "ssh-ed25519",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
    ],
)
def test_invalid_ssh_keys(key):
    with pytest.raises(ValueError):
        validate_ssh_public_key(key)


@pytest.mark.parametrize("name", ["alice", "_svc", "bob-2"])
def test_valid_usernames(name):
    assert validate_username(name) == name


@pytest.mark.parametrize("name", ["Root", "a b", "x\ny", "", "1abc"])
def test_invalid_usernames(name):
    with pytest.raises(ValueError):
        validate_username(name)


# The functions in teg.vm must reject bad input themselves (callers other than the CLI skip
# argparse) and before touching the host: no libvirt connection, no subprocess.


@pytest.fixture
def no_side_effects(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("touched the host before validating input")

    monkeypatch.setattr(vm, "connect", forbidden)
    monkeypatch.setattr(vm.subprocess, "run", forbidden)
    monkeypatch.setattr(vm, "find_ssh_public_key", lambda path=None: KEY)


def test_create_vm_rejects_traversal_before_doing_anything(no_side_effects):
    with pytest.raises(ValueError):
        vm.create_vm("../../etc/x", "srx")


def test_create_vm_rejects_foreign_network(no_side_effects):
    with pytest.raises(ValueError):
        vm.create_vm("srx1", "srx", ["br0"])
    with pytest.raises(ValueError):
        vm.create_vm("srx1", "srx", "br0")  # a single network as a string


def test_set_networks_rejects_foreign_network(no_side_effects):
    with pytest.raises(ValueError):
        vm.set_networks("srx1", ["p2p_1", "br0"])


def test_cloud_init_rejects_injection():
    with pytest.raises(ValueError):
        vm.render_cloud_init("vm1\nruncmd: [reboot]", KEY, "alice")
    with pytest.raises(ValueError):
        vm.render_cloud_init("vm1", KEY + "\nruncmd: [reboot]", "alice")
    with pytest.raises(ValueError):
        vm.render_cloud_init("vm1", KEY, "alice\nsudo: ALL")


def test_validation_errors_are_teg_errors():
    from teg.errors import TegError

    with pytest.raises(TegError):
        validate_vm_name("a/b")
