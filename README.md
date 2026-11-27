# teg

CLI tool for managing libvirt/QEMU VMs and lab networks.

## Prerequisites

- libvirt, QEMU/KVM, `qemu-img` and `genisoimage` on the host
- Python 3.10+
- `libvirt-dev` and `pkg-config` (`libvirt-python` builds from source)
- Base images (qcow2), see below

## Installation

Install a tagged release (replace `vX.Y.Z` with a tag from [Releases](https://github.com/Jitter00/teg/releases)):

```bash
uv tool install git+https://github.com/Jitter00/teg@vX.Y.Z
# or: pipx install git+https://github.com/Jitter00/teg@vX.Y.Z
```

Either command puts `teg` in `~/.local/bin`, which is on your `PATH`.

From a clone, for development:

```bash
uv tool install --editable .   # `teg` on your PATH; code changes take effect immediately
uv sync                        # .venv with teg and the dev tools, for `uv run pytest` etc.
```

### Running with sudo

`create_vm` and `remove_vm` write to `/var/lib/libvirt/images/`, which is owned by root, so they
need sudo (the other commands only need membership of the `libvirt` group). `sudo` searches only
its own `secure_path`, not `~/.local/bin`, so pass the full path:

```bash
sudo "$(command -v teg)" create_vm srx1 --device-type srx
```

## Base images

Appliance VMs are cloned from qcow2 base images in `/var/lib/libvirt/images/`:

| Device type | Base image | Notes |
|-------------|------------|-------|
| `srx` | `default_srx.qcow2` | Juniper vSRX |
| `switch` | `default_switch.qcow2` | Juniper vMX (EVPN/VXLAN) |
| `fortios` | `fortios.qcow2` | FortiOS KVM image |
| `ubuntu24` | `default_ubuntu24.qcow2` | Ubuntu 24.04 cloud image (cloud-init) |

Obtain Juniper/FortiOS images from the vendor; place qcow2 files on the host before creating VMs. Add or change mappings in `teg/vm.py` (`DEFAULT_IMAGES`).

## Creating VMs

VM names must be valid hostnames: 1-63 letters, digits and hyphens, starting and ending with a
letter or digit (for example `vsrx1`, `ubuntu24-1`). The name becomes the guest's hostname and
part of its disk file name. VMs can only be attached to `default` and teg's `p2p_<n>` networks.

### Juniper vSRX

Place `default_srx.qcow2` in `/var/lib/libvirt/images/`, then:

```bash
teg create_vm srx1 --device-type srx
```

Specs: 4 GB RAM, 2 vCPUs, virtio NICs.

### Juniper vMX (switch)

Place `default_switch.qcow2` in `/var/lib/libvirt/images/`, then:

```bash
teg create_vm vmx1 --device-type switch
```

Specs: 16 GB RAM, 4 vCPUs, virtio NICs.

### FortiOS

Place `fortios.qcow2` in `/var/lib/libvirt/images/`, then:

```bash
teg create_vm fortigate1 --device-type fortios
```

Specs: 2 GB RAM, 1 vCPU, e1000 NICs.

### Ubuntu 24.04 (cloud-init)

Place the Ubuntu 24.04 cloud image as `default_ubuntu24.qcow2` in `/var/lib/libvirt/images/`, then:

```bash
sudo "$(command -v teg)" create_vm ubuntu24-1 --device-type ubuntu24
```

Under sudo, the VM user and SSH key still come from the invoking user (`$SUDO_USER`), not root.

No installer runs. teg builds a cloud-init NoCloud seed ISO (`/var/lib/libvirt/images/<name>-seed.iso`)
from `teg/cloud-init/user-data`. The seed creates a user named after your local `$USER`, gives it
passwordless sudo, and adds your SSH public key to it (`~/.ssh/id_ed25519.pub`, falling back to
`~/.ssh/id_rsa.pub`). Then connect:

```bash
virsh domifaddr ubuntu24-1
ssh $USER@<ip>
```

Options: `--ssh-key PATH` picks a different public key; `--user-data PATH` uses your own user-data
template. In a template, `${hostname}`, `${username}` and `${ssh_key}` are replaced with real values.

Specs: 2 GB RAM, 2 vCPUs, virtio disk/NICs, 20G disk (the root filesystem grows on first boot).

## Networks

Create point-to-point lab networks (`p2p_1`, `p2p_2`, …):

```bash
teg create_p2p_network
```

Attach networks when creating a VM:

```bash
teg create_vm srx1 --device-type srx --networks p2p_1 p2p_2
teg create_vm ubuntu24-1 --device-type ubuntu24 --networks p2p_1
```

Update networks on an existing VM:

```bash
teg list_networks srx1
teg update_networks srx1 --networks p2p_1 p2p_3
```

The `default` libvirt network is always attached.

## VM lifecycle

```bash
teg start_vm srx1 vmx1
teg stop_vm srx1          # stop specific VMs
teg stop_vm               # stop all running VMs
sudo "$(command -v teg)" remove_vm srx1   # stop, undefine, delete <name>.qcow2 and <name>-seed.iso
```

`remove_vm` lists the files it will delete and asks for confirmation (`-y` skips the prompt).
It only deletes files in `/var/lib/libvirt/images/` and never the base images.

Each `create_vm` run writes a per-VM disk snapshot to `/var/lib/libvirt/images/<vm_name>.qcow2`.

## Command reference

```bash
teg --version
teg create_vm <name> [--device-type srx|switch|fortios|ubuntu24] [--networks NET ...] [--ssh-key PATH] [--user-data PATH]
teg create_p2p_network
teg start_vm <name> [name ...]
teg stop_vm [name ...]
teg remove_vm <name> [name ...] [-y]
teg list_networks <name>
teg update_networks <name> [--networks NET ...]
```

## Development

```bash
uv run pytest                              # tests
uv run ruff check . && uv run ruff format .  # lint and format
```

Work happens in branches and pull requests; the PR title decides the next version.
See [CONTRIBUTING.md](CONTRIBUTING.md). Planned work: [TODO.md](TODO.md) and [PLAN.md](PLAN.md).

## License

MIT, see [LICENSE](LICENSE).
