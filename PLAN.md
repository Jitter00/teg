# Plan: teg as an MCP server

Goal: expose teg to Claude Code (and other MCP clients) as a local MCP server, partly to gain
hands-on MCP experience. Keep teg small and imperative (create a VM, add a link) rather than
competing with declarative lab tools like netlab.

## Action plan: going public

Rulesets need a public repository on GitHub Free (a private one returns HTTP 403), so the
branch protection waits until the repository is public.

1. **Review** the repository on GitHub one last time: no personal paths, secrets or licensed images.
2. **Make it public:**
   `gh repo edit Jitter00/teg --visibility public --accept-visibility-change-consequences`
3. **Protect `main`** with the ruleset kept in the repository:
   `gh api -X POST repos/Jitter00/teg/rulesets --input .github/rulesets/protect-main.json`
   - requires a PR (no direct pushes, also not for admins), squash merge only
   - requires `ci-ok` from GitHub Actions (`integration_id` 15368), with the branch up to date
   - blocks force pushes and deletion; no bypass actors (release-please merges through a PR too)
   - to change it later, edit the JSON and `PUT repos/Jitter00/teg/rulesets/<id>` with it
4. **Verify:**
   - `gh api repos/Jitter00/teg/rulesets` lists `protect-main` as active
   - a direct `git push origin main` is rejected
   - an open PR shows `ci-ok` as required
5. **Check the release token** on the first `feat:`, `fix:` or `docs:` merge: the Release PR
   that release-please opens must get CI runs. If it doesn't, `RELEASE_PLEASE_TOKEN` is
   missing, expired or lacks *Contents* / *Pull requests* write.
6. **Token expiry:** put a reminder before the `RELEASE_PLEASE_TOKEN` expiry date. An expired
   token fails silently: Release PRs just stop getting CI.
7. **Archive the old GitLab repository** (it keeps the pre-publication history).

Local development setup (any time, once):

```bash
uv tool install --editable .   # `teg` in ~/.local/bin, on PATH; code changes apply immediately
uv sync                        # .venv with the dev tools (pytest, ruff)
sudo rm /usr/bin/teg           # the old symlink into venv/
rm -rf venv teg.egg-info       # leftovers from the setup.py era
```

Until the storage-pool refactor, `create_vm` and `remove_vm` need `sudo "$(command -v teg)" ...`.

## Architecture

- **MCP server** (stdio, not HTTP) wrapping `teg/vm.py` and `teg/network.py`, returning structured
  data instead of printing.
- **Hooks** in Claude Code settings:
  - PreToolUse on `mcp__teg__remove_.*`: ask before deleting.
  - PostToolUse on create/remove: audit log, and a reminder to register VMs in NetBox.
- **Skill** (`SKILL.md`) with lab-building conventions: device types, getting the IP with
  `virsh domifaddr`, p2p network usage.
- Later, package all three as a **Claude Code plugin** for sharing.

## Order of work

1. ~~Remove ISO-based installs (`create_vm_from_iso`); Linux VMs use cloud-init only.~~ Done.
1. ~~CI and releases~~ (see CONTRIBUTING.md): `pyproject.toml` + uv, ruff, pytest, PR-title check,
   `ci-ok` gate, release-please (Release PR, tag + GitHub Release, no PyPI), Dependabot.
   Next tests: libvirt's `test:///default` driver for integration tests (needs the libvirt URI to
   be configurable instead of the hardcoded `qemu:///system`).
2. ~~Input validation~~ (`teg/validation.py`):
   - VM names for `create_vm` are DNS labels (they become the hostname): fixes path traversal
     into the root-written disk path and injection into cloud-init YAML.
   - Networks: only `default` and `p2p_<n>` (`create_vm`, `update_networks`).
   - cloud-init username and SSH key: one well-formed line each.
   - `start_vm`/`stop_vm`/`list_networks`/`remove_vm` stay permissive: they only look names up in
     libvirt, and `remove_vm` already deletes only files directly inside the images directory.
3. ~~Storage-pool refactor~~: disks are qcow2 overlays created with `pool.createXML()`, seed ISOs
   are uploaded with `vol.upload()`, removal uses `vol.delete()`. No sudo anywhere; verified on the
   real host (create, boot, cloud-init login, remove) as a normal `libvirt` group member.
4. ~~Config file~~ (`teg/config.py`): `~/.config/teg/config.toml` / `$TEG_CONFIG` for the libvirt
   URI, the storage pool and device-type to base-image mappings; `$TEG_LIBVIRT_URI` overrides the URI.
   Tests run against libvirt's `test:///default` driver.
5. ~~MCP server~~ (`teg mcp`, `teg/mcp_server.py`, mcp SDK 2.x): the tools below. VMs created by teg
   carry `<metadata><teg:vm device_type=... user=.../>`; `remove_vm` over MCP only removes those.
6. ~~Hooks, skill, plugin~~ (`plugin/`, marketplace in `.claude-plugin/marketplace.json`):
   PreToolUse `ask` on `mcp__plugin_teg_teg__remove_*`, PostToolUse audit log, skill `teg-lab`.

Left for later: the NetBox reminder from the original idea is specific to one setup, so it is not
in the public plugin; add it as a personal PostToolUse hook on `mcp__plugin_teg_teg__create_vm`.

## Tools

| Tool | Kind | Notes |
|---|---|---|
| `list_vms` | read | name, state, device type, networks |
| `get_vm` | read | state, interfaces, networks, IPs, SSH hint |
| `list_lab_networks` | read | p2p networks, bridges, attached VMs |
| `list_device_types` | read | specs and whether each base image exists |
| `create_vm` | write | name, device_type, networks; no `--user-data`/`--ssh-key` paths |
| `start_vm` / `stop_vm` | write | `stop_vm` requires names (no "stop all") |
| `create_lab_network` | write | `count` parameter |
| `attach_network` / `detach_network` | write | split from `update_networks`, which replaces the whole list |
| `remove_vm` | destructive | ask-hook; consider limiting to teg-created VMs (domain `<metadata>` tag) |
| `remove_lab_network` | destructive | refuse if VMs are still attached |

Use MCP tool annotations (`readOnlyHint`, `destructiveHint`). Errors should be useful, for example
"VM 'srx2' not found, did you mean 'srx1'?".

## Security notes

- Access to `qemu:///system` is root-equivalent. Never add raw XML, custom disk paths or
  free-form ISO path parameters.
- Treat guest-reported data (DHCP hostnames etc.) as untrusted; it is a prompt-injection channel.
- Check free RAM and the running VM count before `create_vm` (a vMX takes 16 GB).
- Hooks are guardrails, not a boundary: Bash, `virsh` and the editable install can get around them.
  Real isolation means running Claude Code in a sandbox VM (nested virtualization works on this host:
  `kvm_intel` nested=Y, and `install_vm` already uses `host-passthrough`).
- teg needs no sudo any more; never set up passwordless sudo for it (`~/.local/bin/teg` is an
  editable install from this repo).

## Prior art (checked 2026-11-27)

- ipspace/netlab (declarative labs, libvirt provider), karmab/kcli, containerlab + vrnetlab.
- MCP: xorrkaz/cml-mcp, ChistokhinSV/gns3-mcp, MatiasVara/libvirt-mcp (experimental),
  steinzi/netlab-mcp.
