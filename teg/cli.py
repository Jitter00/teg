#!/usr/bin/env python3
import argparse
import sys
from importlib.metadata import version

import argcomplete

from teg.network import create_p2p_network
from teg.validation import argparse_type, validate_network_name, validate_vm_name
from teg.vm import (
    DEVICE_SPECS,
    create_vm,
    has_images_write_access,
    list_active_vm_names,
    list_networks,
    list_stopped_vm_names,
    list_vm_names,
    remove_vm,
    start_vm,
    stop_vm,
    update_networks,
    vm_files_to_remove,
)


def _vm_names_completer(vm_names_func):
    def completer(prefix, parsed_args, **kwargs):
        already_selected = set(getattr(parsed_args, "vm_names", None) or [])
        return [name for name in vm_names_func() if name.startswith(prefix) and name not in already_selected]

    return completer


def main():
    parser = argparse.ArgumentParser(description="Manage virtual machines and networks")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('teg')}")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Start VM command
    start_parser = subparsers.add_parser("start_vm", help="Start one or more existing VMs")
    start_vm_names_arg = start_parser.add_argument("vm_names", nargs="+", help="Names of the VMs to start")
    start_vm_names_arg.completer = _vm_names_completer(list_stopped_vm_names)

    # Stop VM command
    stop_parser = subparsers.add_parser(
        "stop_vm", help="Stop one or more existing VMs, or all VMs if no names are provided"
    )
    stop_vm_names_arg = stop_parser.add_argument(
        "vm_names",
        nargs="*",
        help="Names of the VMs to stop (if none provided, all running VMs will be stopped)",
    )
    stop_vm_names_arg.completer = _vm_names_completer(list_active_vm_names)

    # Remove VM command
    remove_parser = subparsers.add_parser(
        "remove_vm", help="Stop, undefine and delete the disk/seed files of one or more VMs"
    )
    remove_vm_names_arg = remove_parser.add_argument("vm_names", nargs="+", help="Names of the VMs to remove")
    remove_vm_names_arg.completer = _vm_names_completer(list_vm_names)
    remove_parser.add_argument("-y", "--yes", action="store_true", help="Do not ask for confirmation")

    # Create VM command
    create_parser = subparsers.add_parser("create_vm", help="Create a new VM from a base image")
    create_parser.add_argument(
        "vm_name", type=argparse_type(validate_vm_name), help="Name for the new VM (letters, digits, hyphens)"
    )
    create_parser.add_argument(
        "--device-type", choices=sorted(DEVICE_SPECS), help="Type of device to create (determines base image)"
    )
    create_parser.add_argument(
        "--networks",
        nargs="+",
        type=argparse_type(validate_network_name),
        help="p2p networks to connect to the VM (default is always attached)",
    )
    create_parser.add_argument(
        "--ssh-key",
        help="SSH public key to inject via cloud-init (cloud-init device types only; "
        "default: ~/.ssh/id_ed25519.pub or ~/.ssh/id_rsa.pub)",
    )
    create_parser.add_argument(
        "--user-data", help="Override the cloud-init user-data template (cloud-init device types only)"
    )

    # Update VM networks command
    update_networks_parser = subparsers.add_parser(
        "update_networks", help="Update the network interfaces of a VM"
    )
    update_networks_parser.add_argument("vm_name", help="Name of the VM to update")
    update_networks_parser.add_argument(
        "--networks",
        nargs="+",
        type=argparse_type(validate_network_name),
        help="List of networks to connect to the VM (default network will always be present)",
    )

    # List networks command
    list_networks_parser = subparsers.add_parser("list_networks", help="List networks attached to a VM")
    list_networks_parser.add_argument("vm_name", help="Name of the VM to query")

    # Create P2P network command
    subparsers.add_parser("create_p2p_network", help="Create a new point-to-point network")

    argcomplete.autocomplete(parser)
    args = parser.parse_args()

    if args.command == "start_vm":
        success = start_vm(*args.vm_names)
        sys.exit(0 if success else 1)

    elif args.command == "stop_vm":
        success = stop_vm(*args.vm_names)
        sys.exit(0 if success else 1)

    elif args.command == "remove_vm":
        if not has_images_write_access("remove_vm"):
            sys.exit(1)
        if not args.yes:
            print("This will stop and undefine the following VMs and delete their files:")
            for name in args.vm_names:
                is_defined, files = vm_files_to_remove(name)
                if not is_defined and not files:
                    print(f"  {name}: not found")
                    continue
                print(f"  {name}" + ("" if is_defined else " (not defined; leftover files only)"))
                for path in files:
                    print(f"    {path}")
            if input("Proceed? [y/N] ").strip().lower() not in ("y", "yes"):
                print("Aborted")
                sys.exit(1)
        success = remove_vm(*args.vm_names)
        sys.exit(0 if success else 1)

    elif args.command == "create_vm":
        success = create_vm(
            args.vm_name,
            args.device_type,
            args.networks,
            ssh_key_path=args.ssh_key,
            user_data_path=args.user_data,
        )
        sys.exit(0 if success else 1)

    elif args.command == "update_networks":
        success = update_networks(args.vm_name, args.networks)
        sys.exit(0 if success else 1)

    elif args.command == "list_networks":
        networks = list_networks(args.vm_name)
        if networks is not None:
            print("\n".join(networks))
            sys.exit(0)
        sys.exit(1)

    elif args.command == "create_p2p_network":
        network_name = create_p2p_network()
        print(f"Created point-to-point network: {network_name}")
        sys.exit(0)

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
