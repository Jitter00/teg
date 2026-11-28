"""
teg configuration: ~/.config/teg/config.toml (or $TEG_CONFIG), merged over built-in defaults.

    libvirt_uri = "qemu:///system"   # $TEG_LIBVIRT_URI overrides it
    storage_pool = "default"         # libvirt pool holding the base images and VM disks

    [images]                         # device type -> base image volume in that pool
    srx = "default_srx.qcow2"
    ubuntu24 = "my-ubuntu-24.04.qcow2"

Every key is optional; anything not set keeps its default.
"""

import os
import sys
from functools import lru_cache
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from teg.errors import TegError

DEFAULTS = {
    "libvirt_uri": "qemu:///system",
    "storage_pool": "default",
    "images": {
        "srx": "default_srx.qcow2",
        "switch": "default_switch.qcow2",
        "fortios": "fortios.qcow2",
        "ubuntu24": "default_ubuntu24.qcow2",
    },
}


def config_path():
    if os.environ.get("TEG_CONFIG"):
        return Path(os.environ["TEG_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "teg" / "config.toml"


@lru_cache(maxsize=1)
def load_config():
    """Return the effective configuration (cached; call load_config.cache_clear() to reload)."""
    config = {**DEFAULTS, "images": dict(DEFAULTS["images"])}
    path = config_path()
    if path.is_file():
        try:
            with path.open("rb") as f:
                user = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise TegError(f"cannot read {path}: {e}") from e
        unknown = set(user) - set(DEFAULTS)
        if unknown:
            raise TegError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
        for key in ("libvirt_uri", "storage_pool"):
            if key in user:
                if not isinstance(user[key], str) or not user[key]:
                    raise TegError(f"{path}: {key} must be a non-empty string")
                config[key] = user[key]
        images = user.get("images", {})
        if not isinstance(images, dict) or not all(
            isinstance(v, str) and v and "/" not in v for v in images.values()
        ):
            raise TegError(f"{path}: [images] values must be volume names in the storage pool")
        config["images"].update(images)
    if os.environ.get("TEG_LIBVIRT_URI"):
        config["libvirt_uri"] = os.environ["TEG_LIBVIRT_URI"]
    return config
