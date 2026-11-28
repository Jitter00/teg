"""CLI smoke tests: run the installed `teg` command, no libvirt daemon needed."""

import subprocess
from importlib.metadata import version

from teg import cli, vm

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


def test_expand_vm_names_keeps_plain_names_and_reports_unmatched_patterns():
    existing = ["vsrx1", "vsrx2", "vmx1", "u1"]
    assert cli._expand_vm_names(["vsrx*"], existing) == (["vsrx1", "vsrx2"], [])
    assert cli._expand_vm_names(["u1", "v?x1", "vsrx[12]", "vsrx1"], existing) == (
        ["u1", "vmx1", "vsrx1", "vsrx2"],
        [],
    )
    # a plain name is passed through even if no such VM exists; remove_vm reports it
    assert cli._expand_vm_names(["gone", "fw*"], existing) == (["gone"], ["fw*"])


def test_remove_vm_glob_removes_only_matching_vms(lab, capsys):
    for name in ("vsrx1", "vsrx2", "vmx1"):
        vm.create_vm(name, "srx")

    assert cli.main(["remove_vm", "-y", "vsrx*"]) == 0
    assert sorted(vm.list_vm_names()) == ["test", "vmx1"]
    out = capsys.readouterr().out
    assert "vsrx1: undefined" in out and "vsrx2: undefined" in out


def test_remove_vm_glob_prompt_lists_the_expanded_names(lab, capsys, monkeypatch):
    for name in ("vsrx1", "vsrx2"):
        vm.create_vm(name, "srx")
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    assert cli.main(["remove_vm", "vsrx*"]) == 1
    out = capsys.readouterr().out
    assert "  vsrx1\n" in out and "  vsrx2\n" in out and "Aborted" in out
    assert sorted(vm.list_vm_names()) == ["test", "vsrx1", "vsrx2"]


def test_remove_vm_glob_without_a_match_fails_and_removes_nothing(lab, capsys):
    vm.create_vm("vmx1", "srx")

    assert cli.main(["remove_vm", "-y", "vsrx*"]) == 1
    assert "vsrx*: no VM matches this pattern" in capsys.readouterr().err
    assert sorted(vm.list_vm_names()) == ["test", "vmx1"]


def test_start_and_stop_vm_accept_glob_patterns(lab, capsys):
    for name in ("vsrx1", "vsrx2", "vmx1"):
        vm.create_vm(name, "srx")

    assert cli.main(["stop_vm", "vsrx*"]) == 0
    assert sorted(vm.list_stopped_vm_names()) == ["vsrx1", "vsrx2"]
    assert "vmx1" not in capsys.readouterr().out

    assert cli.main(["start_vm", "vsrx[12]", "vmx1"]) == 0
    assert vm.list_stopped_vm_names() == []
    out = capsys.readouterr().out
    assert "vsrx1: started" in out and "vsrx2: started" in out and "vmx1: already running" in out


def test_stop_vm_glob_without_a_match_fails_and_stops_nothing(lab, capsys):
    vm.create_vm("vmx1", "srx")

    assert cli.main(["stop_vm", "vsrx*"]) == 1
    assert "vsrx*: no VM matches this pattern" in capsys.readouterr().err
    assert vm.list_stopped_vm_names() == []
