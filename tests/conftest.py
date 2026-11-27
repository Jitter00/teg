"""
Fixtures that point teg at libvirt's built-in test driver (test:///default): an in-memory
hypervisor with domains, networks and storage pools, no KVM or root needed.

test:///default keeps its state only while a connection is open, so `lab` holds one for the
duration of a test: each test starts from the driver's pristine state (one network `default`,
one pool `default-pool`, one running domain `test` that teg did not create).
"""

import libvirt
import pytest

from teg import config, vm

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExampleExample user@host"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('libvirt_uri = "test:///default"\nstorage_pool = "default-pool"\n')
    monkeypatch.setenv("TEG_CONFIG", str(cfg))
    monkeypatch.delenv("TEG_LIBVIRT_URI", raising=False)
    config.load_config.cache_clear()

    # cloud-init: a fixed user and key; the test driver can't upload, and CI may lack genisoimage.
    monkeypatch.setattr(vm, "invoking_user", lambda: ("alice", str(tmp_path)))
    monkeypatch.setattr(vm, "find_ssh_public_key", lambda path=None: KEY)
    monkeypatch.setattr(vm, "build_seed_iso", lambda user_data, meta_data, out: out.write_bytes(b"iso"))
    monkeypatch.setattr(vm, "_upload", lambda conn, volume, path: None)
    monkeypatch.setattr(vm, "SHUTDOWN_TIMEOUT", 2)
    # The test driver segfaults in interfaceAddresses for domains it did not create itself.
    monkeypatch.setattr(vm, "_addresses", lambda dom: {})

    conn = libvirt.open("test:///default")
    _reset(conn)
    pool = conn.storagePoolLookupByName("default-pool")
    for image in config.DEFAULTS["images"].values():
        if image != "fortios.qcow2":  # one image missing on purpose
            pool.createXML(
                f"<volume><name>{image}</name><capacity unit='G'>1</capacity>"
                "<target><format type='qcow2'/></target></volume>",
                0,
            )
    yield conn
    conn.close()
    config.load_config.cache_clear()


def _reset(conn):
    """
    Back to the driver's pristine state. Normally closing the last connection resets it, but
    libvirt objects kept alive elsewhere (e.g. in exception tracebacks) can hold a connection
    open, so don't rely on that.
    """
    for dom in conn.listAllDomains(0):
        if dom.name() != "test":
            if dom.isActive():
                dom.destroy()
            dom.undefine()
    for net in conn.listAllNetworks(0):
        if net.name() != "default":
            if net.isActive():
                net.destroy()
            net.undefine()
    for vol in conn.storagePoolLookupByName("default-pool").listAllVolumes(0):
        vol.delete(0)


def volume_names(conn):
    return sorted(v.name() for v in conn.storagePoolLookupByName("default-pool").listAllVolumes(0))
