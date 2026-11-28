#!/usr/bin/env python3
import argparse
import fnmatch
import json
import sys
from importlib.metadata import version

import argcomplete

from teg import network, vm
from teg.errors import TegError
from teg.validation import argparse_type, validate_network_name, validate_vm_name

VM_NAMES_HELP = "VM names or glob patterns (quote them: 'vsrx*')"


def _vm_names_completer(vm_names_func):
    def completer(prefix, parsed_args, **kwargs):
        already_selected = set(getattr(parsed_args, "vm_names", None) or [])
        return [name for name in vm_names_func() if name.startswith(prefix) and name not in already_selected]

    return completer


def build_parser():
    parser = argparse.ArgumentParser(prog="teg", description="Manage lab VMs and networks on libvirt/QEMU")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('teg')}")
    parser.add_argument("--json", action="store_true", help="Print results as JSON")
    sub = parser.add_subparsers(dest="command", metavar="command")
    network_type = argparse_type(validate_network_name)

    sub.add_parser("list_vms", help="List VMs with state, device type and networks")

    p = sub.add_parser("show_vm", help="Show a VM's details, interfaces and IP addresses")
    p.add_argument("vm_name").completer = _vm_names_completer(vm.list_vm_names)

    sub.add_parser("list_device_types", help="List device types and whether their base image is present")

    p = sub.add_parser("create_vm", help="Create and start a VM from a base image")
    p.add_argument(
        "vm_name", type=argparse_type(validate_vm_name), help="Name for the new VM (letters, digits, hyphens)"
    )
    p.add_argument("--device-type", choices=sorted(vm.DEVICE_SPECS), default="srx", help="Default: srx")
    p.add_argument(
        "--networks", nargs="+", type=network_type, help="p2p networks to attach (default always is)"
    )
    p.add_argument(
        "--ssh-key",
        help="SSH public key file for cloud-init device types "
        "(default: ~/.ssh/id_ed25519.pub, then ~/.ssh/id_rsa.pub)",
    )
    p.add_argument("--user-data", help="Override the cloud-init user-data template (cloud-init types only)")

    p = sub.add_parser("start_vm", help="Start one or more VMs")
    p.add_argument("vm_names", nargs="+", help=VM_NAMES_HELP).completer = _vm_names_completer(
        vm.list_stopped_vm_names
    )

    p = sub.add_parser("stop_vm", help="Stop VMs (graceful, forced after 60s); all running VMs if none given")
    p.add_argument("vm_names", nargs="*", help=VM_NAMES_HELP).completer = _vm_names_completer(
        vm.list_active_vm_names
    )

    p = sub.add_parser("remove_vm", help="Stop and undefine VMs and delete their disk and seed volumes")
    p.add_argument("vm_names", nargs="+", help=VM_NAMES_HELP).completer = _vm_names_completer(
        vm.list_vm_names
    )
    p.add_argument("-y", "--yes", action="store_true", help="Do not ask for confirmation")

    p = sub.add_parser("list_networks", help="List the networks attached to a VM")
    p.add_argument("vm_name").completer = _vm_names_completer(vm.list_vm_names)

    p = sub.add_parser("update_networks", help="Set a VM's networks (restarts it if running)")
    p.add_argument("vm_name").completer = _vm_names_completer(vm.list_vm_names)
    p.add_argument(
        "--networks", nargs="+", type=network_type, help="p2p networks, in order (default stays first)"
    )

    for name, verb in (("attach_network", "Attach a VM to"), ("detach_network", "Detach a VM from")):
        p = sub.add_parser(name, help=f"{verb} a p2p network (applies on next restart)")
        p.add_argument("vm_name").completer = _vm_names_completer(vm.list_vm_names)
        p.add_argument("network", type=network_type)
        p.add_argument("--restart", action="store_true", help="Restart the VM now if it is running")

    p = sub.add_parser("create_p2p_network", help="Create point-to-point networks (p2p_1, p2p_2, ...)")
    p.add_argument("--count", type=int, default=1, help="How many to create (default 1)")
    p.add_argument("--reuse", action="store_true", help="Hand out p2p networks no VM uses first")

    p = sub.add_parser("remove_p2p_network", help="Remove p2p networks that no VM uses")
    p.add_argument("networks", nargs="+", type=network_type)

    sub.add_parser("list_lab_networks", help="List the default and p2p networks with their VMs")
    sub.add_parser("mcp", help="Run the teg MCP server on stdio (for Claude Code and other MCP clients)")
    return parser


def _expand_vm_names(args, existing):
    """
    Replace glob patterns (*, ?, [...]) with the existing VM names they match, keeping order and
    dropping duplicates. Plain names pass through untouched. Returns (names, unmatched patterns).
    """
    names, unmatched = [], []
    for arg in args:
        if any(ch in arg for ch in "*?["):
            matches = sorted(n for n in existing if fnmatch.fnmatchcase(n, arg))
            if not matches:
                unmatched.append(arg)
        else:
            matches = [arg]
        names += [name for name in matches if name not in names]
    return names, unmatched


def _resolve_vm_names(args):
    """Expand patterns against the host's VMs, reporting those that match nothing: (names, all_matched)."""
    if not any(ch in arg for arg in args for ch in "*?["):
        return list(dict.fromkeys(args)), True
    names, unmatched = _expand_vm_names(args, vm.list_vm_names())
    for pattern in unmatched:
        print(f"{pattern}: no VM matches this pattern", file=sys.stderr)
    return names, not unmatched


def _confirm_remove(names):
    print("This will stop and undefine the following VMs and delete their files:")
    for name in names:
        try:
            is_defined, files = vm.preview_remove(name)
        except TegError as e:
            print(f"  {name}: {e}")
            continue
        if not is_defined and not files:
            print(f"  {name}: not found")
            continue
        print(f"  {name}" + ("" if is_defined else " (not defined; leftover files only)"))
        for path in files:
            print(f"    {path}")
    return input("Proceed? [y/N] ").strip().lower() in ("y", "yes")


def _each(names, func):
    """Run func per name, reporting each failure; returns (results, all_ok)."""
    results, ok = [], True
    for name in names:
        try:
            results.append(func(name))
        except TegError as e:
            print(f"{name}: {e}", file=sys.stderr)
            ok = False
    return results, ok


def _print_table(rows, columns):
    if not rows:
        print("(none)")
        return
    cells = [[str(c(row) if callable(c) else row.get(c, "")) for _, c in columns] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, (h, _) in enumerate(columns)]
    print("  ".join(h.ljust(w) for (h, _), w in zip(columns, widths, strict=True)).rstrip())
    for r in cells:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip())


def _print_results(results, empty="nothing to do"):
    for r in results:
        print(f"{r['name']}: {r['result']}")
    if not results:
        print(empty)


def run(args):
    """Execute a parsed command; return (result for --json, human-readable printer, success)."""
    c = args.command
    if c == "list_vms":
        rows = vm.list_vms()
        cols = [
            ("NAME", "name"),
            ("STATE", "state"),
            ("TYPE", lambda r: r["device_type"] or "-"),
            ("NETWORKS", lambda r: ",".join(r["networks"])),
        ]
        return rows, lambda: _print_table(rows, cols), True

    if c == "show_vm":
        info = vm.get_vm(args.vm_name)

        def show():
            kind = info["device_type"] or "not created by teg"
            print(f"{info['name']}: {info['state']}, {kind}, {info['memory_mib']} MiB, {info['vcpus']} vCPU")
            for i in info["interfaces"]:
                addrs = " ".join(i["addresses"])
                print(f"  {i['network']:<10} {i['mac'] or '-':<18} {i['model'] or '-':<7} {addrs}".rstrip())
            if "ssh" in info:
                print(f"  login: {info['ssh']}")

        return info, show, True

    if c == "list_device_types":
        rows = vm.list_device_types()
        present = {True: "yes", False: "MISSING", None: "?"}
        cols = [
            ("TYPE", "device_type"),
            ("MEMORY", lambda r: f"{r['memory_mib']} MiB"),
            ("VCPUS", "vcpus"),
            ("NIC", "nic_model"),
            ("BASE IMAGE", "base_image"),
            ("PRESENT", lambda r: present[r["base_image_present"]]),
        ]
        return rows, lambda: _print_table(rows, cols), True

    if c == "create_vm":
        info = vm.create_vm(args.vm_name, args.device_type, args.networks, args.ssh_key, args.user_data)

        def created():
            print(f"VM {info['name']} created and started")
            if vm.DEVICE_SPECS[args.device_type].get("cloud_init"):
                print(f"Once cloud-init finishes, `teg show_vm {info['name']}` shows its IP and ssh command")

        return info, created, True

    if c == "start_vm":
        names, matched = _resolve_vm_names(args.vm_names)
        results, ok = _each(names, vm.start_vm)
        return results, lambda: _print_results(results), ok and matched

    if c == "stop_vm":
        if args.vm_names:
            names, matched = _resolve_vm_names(args.vm_names)
        else:
            names, matched = vm.list_active_vm_names(), True
        results, ok = _each(names, vm.stop_vm)
        empty = "No running VMs" if matched else "nothing to do"
        return results, lambda: _print_results(results, empty), ok and matched

    if c == "remove_vm":
        names, matched = _resolve_vm_names(args.vm_names)
        if not names:
            return [], lambda: print("Nothing to remove"), False
        if not args.yes and not _confirm_remove(names):
            return None, lambda: print("Aborted"), False
        results, ok = _each(names, vm.remove_vm)
        ok = ok and matched

        def removed():
            for r in results:
                line = "undefined" if r["undefined"] else "was not defined"
                if r["deleted"]:
                    line += f", deleted {', '.join(r['deleted'])}"
                print(f"{r['name']}: {line}")

        return results, removed, ok

    if c == "list_networks":
        nets = vm.list_networks(args.vm_name)
        return nets, lambda: print("\n".join(nets)), True

    if c in ("update_networks", "attach_network", "detach_network"):
        if c == "update_networks":
            result = vm.set_networks(args.vm_name, args.networks, restart=True)
        else:
            func = vm.attach_network if c == "attach_network" else vm.detach_network
            result = func(args.vm_name, args.network, restart=args.restart)

        def updated():
            print(f"{result['name']}: {', '.join(result['networks'])}")
            if result["restart_required"]:
                print("The VM is running: the change applies after it restarts (or use --restart)")

        return result, updated, True

    if c == "create_p2p_network":
        nets = network.create_p2p_networks(args.count, reuse=args.reuse)
        return (
            nets,
            lambda: [
                print(f"{'Reused' if n['reused'] else 'Created'} {n['name']} (bridge {n['bridge']})")
                for n in nets
            ],
            True,
        )

    if c == "remove_p2p_network":
        results, ok = _each(args.networks, network.remove_p2p_network)
        return results, lambda: [print(f"Removed {r['name']}") for r in results], ok

    if c == "list_lab_networks":
        rows = network.list_lab_networks()
        cols = [
            ("NAME", "name"),
            ("BRIDGE", "bridge"),
            ("ACTIVE", "active"),
            ("VMS", lambda r: ",".join(r["vms"])),
        ]
        return rows, lambda: _print_table(rows, cols), True

    raise AssertionError(c)


def main(argv=None):
    parser = build_parser()
    argcomplete.autocomplete(parser)
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 1
    if args.command == "mcp":
        from teg.mcp_server import main as mcp_main

        mcp_main()
        return 0
    try:
        result, show, ok = run(args)
    except TegError as e:
        print(f"teg: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        show()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
