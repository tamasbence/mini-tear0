import os

import pytest

from services.common.catalog import FakeCatalog
from services.common.settings import Settings, ensure_rucio_config, render_rucio_config


def test_defaults_and_env_overrides(monkeypatch):
    monkeypatch.setenv("RULE_LIFETIME_SECONDS", "7200")
    monkeypatch.setenv("RUCIO_RSE", "OTHER_DISK")
    s = Settings()
    assert s.catalog_settings.rule_lifetime_seconds == 7200
    assert s.catalog_settings.rse == "OTHER_DISK"
    assert s.catalog_settings.scope == "data26_demo"


def test_fake_catalog_backend(monkeypatch):
    monkeypatch.setenv("CATALOG_BACKEND", "fake")
    assert isinstance(Settings().make_catalog(), FakeCatalog)
    monkeypatch.setenv("CATALOG_BACKEND", "carrier-pigeon")
    with pytest.raises(ValueError):
        Settings().make_catalog()


def test_rucio_config_rendering():
    assert render_rucio_config({}) is None
    text = render_rucio_config({"RUCIO_URL": "http://rucio-server", "RUCIO_PASSWORD": "pw"})
    assert "rucio_host = http://rucio-server" in text and "auth_host = http://rucio-server" in text
    assert "account = tier0" in text and "username = tier0" in text and "password = pw" in text


def test_ensure_rucio_config_writes_private_file(monkeypatch, tmp_path):
    monkeypatch.delenv("RUCIO_CONFIG", raising=False)
    monkeypatch.setenv("RUCIO_URL", "http://rucio-server")
    path = tmp_path / "rucio.cfg"
    ensure_rucio_config(path)
    assert os.environ["RUCIO_CONFIG"] == str(path)
    assert path.stat().st_mode & 0o777 == 0o600
    other = tmp_path / "other.cfg"
    ensure_rucio_config(other)  # an existing config is respected
    assert not other.exists()
