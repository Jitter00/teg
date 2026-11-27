import pytest

from teg import config
from teg.errors import TegError


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setenv("TEG_CONFIG", str(path))
    monkeypatch.delenv("TEG_LIBVIRT_URI", raising=False)
    config.load_config.cache_clear()
    yield path
    config.load_config.cache_clear()


def test_defaults_without_a_file(cfg):
    assert config.load_config() == config.DEFAULTS


def test_file_overrides_and_merges_images(cfg):
    cfg.write_text('storage_pool = "labs"\n[images]\nubuntu24 = "noble.qcow2"\n')
    c = config.load_config()
    assert c["storage_pool"] == "labs"
    assert c["libvirt_uri"] == "qemu:///system"
    assert c["images"]["ubuntu24"] == "noble.qcow2"
    assert c["images"]["srx"] == "default_srx.qcow2"


def test_env_overrides_uri(cfg, monkeypatch):
    cfg.write_text('libvirt_uri = "qemu+ssh://lab/system"\n')
    monkeypatch.setenv("TEG_LIBVIRT_URI", "test:///default")
    assert config.load_config()["libvirt_uri"] == "test:///default"


@pytest.mark.parametrize(
    "content",
    [
        "unknown = 1\n",
        "storage_pool = 3\n",
        '[images]\nsrx = "../../etc/shadow"\n',
        "not toml at all [",
    ],
)
def test_bad_files_are_rejected(cfg, content):
    cfg.write_text(content)
    with pytest.raises(TegError):
        config.load_config()


def test_default_location_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.delenv("TEG_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.config_path() == tmp_path / "teg" / "config.toml"
