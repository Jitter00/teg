"""Opening the libvirt connection."""

from contextlib import contextmanager

import libvirt

from teg.config import load_config
from teg.errors import TegError

# teg reports libvirt errors itself; stop libvirt from also printing every one
# (e.g. "Domain not found") straight to stderr.
libvirt.registerErrorHandler(lambda _ctx, _err: None, None)


@contextmanager
def connect():
    """Yield a libvirt connection to the configured URI and close it afterwards."""
    uri = load_config()["libvirt_uri"]
    try:
        conn = libvirt.open(uri)
    except libvirt.libvirtError as e:
        raise TegError(
            f"cannot connect to libvirt at {uri}: {e}. "
            "Is libvirtd running, and are you in the 'libvirt' group?"
        ) from e
    try:
        yield conn
    finally:
        conn.close()
