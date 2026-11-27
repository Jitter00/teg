"""
Validation for names and values that teg puts into file paths, libvirt XML and cloud-init YAML.

Each validator returns the value unchanged or raises ValidationError with a message meant for the
user. The CLI wraps them as argparse types; the functions in teg.vm call them too, because other
callers (such as a future MCP server) skip the CLI.
"""

import argparse
import re

from teg.errors import TegError


class ValidationError(TegError, ValueError):
    """Invalid input; a ValueError for argparse/pydantic, a TegError for teg's error handling."""


# A DNS label: the VM name also becomes the guest's hostname (and systemd rejects "_" there).
# No "/" or ".." means no path traversal; no whitespace or ":" means no YAML injection.
VM_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")

# Only libvirt's NAT network and teg's own point-to-point networks, so a VM can't be attached
# to some other network on the host (for example one bridged to the LAN).
NETWORK_NAME_RE = re.compile(r"^(?:default|p2p_[0-9]{1,4})$")

# POSIX portable user name, as used for the cloud-init user.
USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

# One OpenSSH public key line: type, base64 blob, optional comment; printable, no newlines.
SSH_KEY_RE = re.compile(r"^(?:ssh-|ecdsa-|sk-)[A-Za-z0-9@.-]+ [A-Za-z0-9+/=]+(?: [\x20-\x7e]*)?$")


def validate_vm_name(name):
    if not isinstance(name, str) or not VM_NAME_RE.match(name):
        raise ValidationError(
            f"invalid VM name {name!r}: use 1-63 letters, digits and hyphens, "
            "starting and ending with a letter or digit"
        )
    return name


def validate_network_name(name):
    if not isinstance(name, str) or not NETWORK_NAME_RE.match(name):
        raise ValidationError(
            f"invalid network {name!r}: only 'default' and teg's 'p2p_<n>' networks are allowed"
        )
    return name


def validate_username(name):
    if not isinstance(name, str) or not USERNAME_RE.match(name):
        raise ValidationError(f"invalid user name {name!r} for the cloud-init user")
    return name


def validate_ssh_public_key(key):
    if not isinstance(key, str) or not SSH_KEY_RE.match(key):
        raise ValidationError(
            "invalid SSH public key: expected one line such as 'ssh-ed25519 AAAA... comment'"
        )
    return key


def argparse_type(validator):
    """Turn a validator into an argparse `type=`, so bad input gets a normal usage error."""

    def check(value):
        try:
            return validator(value)
        except ValueError as e:
            raise argparse.ArgumentTypeError(str(e)) from None

    check.__name__ = validator.__name__.removeprefix("validate_")
    return check
