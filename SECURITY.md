# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub:
**Security → Report a vulnerability** on this repository
([direct link](https://github.com/Jitter00/teg/security/advisories/new)). Don't open a public
issue for them.

Include what you found, how to reproduce it and what an attacker could do with it. This is a
personal project maintained in spare time: expect an acknowledgement within a week or so. Fixes
go out as a normal release (see [Releases](https://github.com/Jitter00/teg/releases)).

## Supported versions

Only the latest release gets fixes.

## Scope

teg drives a local libvirt host on behalf of the user who runs it. In scope, for example:

- input that escapes teg's validation into libvirt XML, cloud-init YAML or file paths
- the MCP server doing something its tools say they don't (attaching a VM to a network other
  than `default` or `p2p_<n>`, removing a VM teg didn't create, reading files from the host)
- the plugin's hooks failing to ask before a removal

Out of scope:

- anything that already needs membership of the `libvirt` group or root: access to
  `qemu:///system` is root-equivalent by design (see the README's Security section)
- the security of the guest images themselves (vSRX, vMX, FortiOS, Ubuntu) and of their configs
- an MCP client or model choosing to call a tool the user allowed it to call
