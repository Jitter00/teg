# teg

teg builds network labs (Juniper vSRX/vMX, FortiOS, Ubuntu VMs and point-to-point links) on
this machine's libvirt/KVM host. See README.md for the CLI and PLAN.md for the design.

## Building or changing labs

- Use teg's MCP tools (`mcp__plugin_teg_teg__*`) and follow the `teg-lab` skill. Only the tools
  ask before removals, write the audit log and refuse to remove VMs teg didn't create.
- If the MCP tools aren't available (the plugin isn't installed or enabled), say so and ask
  before falling back to the `teg` CLI. Through the CLI:
  - never run `remove_vm` or `remove_p2p_network` without the user's explicit go-ahead, and
    never with `-y` unless the user asked for it
  - get links with `teg create_p2p_network --count <links> --reuse`, so unused p2p networks are
    handed out before new ones are created
  - leave VMs teg didn't create alone (`teg list_vms` shows `-` as their type)

## Development

- `uv sync`, then `uv run ruff format`, `uv run ruff check` and `uv run pytest` (tests use
  libvirt's `test:///default` driver, no KVM needed).
- Branches and PRs only; the PR title is a Conventional Commit and decides the next version
  (see CONTRIBUTING.md).
