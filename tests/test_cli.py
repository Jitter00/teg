"""CLI smoke tests: run the installed `teg` command, no libvirt daemon needed."""

import subprocess
from importlib.metadata import version

COMMANDS = {
    "list_vms",
    "show_vm",
    "list_device_types",
    "create_vm",
    "start_vm",
    "stop_vm",
    "remove_vm",
    "list_networks",
    "update_networks",
    "attach_network",
    "detach_network",
    "create_p2p_network",
    "remove_p2p_network",
    "list_lab_networks",
    "mcp",
}


def run_teg(*args):
    return subprocess.run(["teg", *args], capture_output=True, text=True, check=False)


def test_help_lists_all_commands():
    result = run_teg("--help")
    assert result.returncode == 0
    for command in COMMANDS:
        assert command in result.stdout


def test_version_matches_package_metadata():
    result = run_teg("--version")
    assert result.returncode == 0
    assert result.stdout.strip() == f"teg {version('teg')}"


def test_iso_install_command_is_gone():
    result = run_teg("create_vm_from_iso", "x")
    assert result.returncode != 0
    assert "invalid choice" in result.stderr


def test_create_vm_rejects_unknown_device_type():
    result = run_teg("create_vm", "x", "--device-type", "nope")
    assert result.returncode != 0
    assert "invalid choice" in result.stderr
