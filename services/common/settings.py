"""Service configuration from environment variables (ConfigMap / Secret / compose env)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import CatalogSettings, FakeCatalog, RucioCatalog, RucioClientCatalog

log = logging.getLogger(__name__)


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: _env(
        "DATABASE_URL", "postgresql+psycopg://tier0:tier0@localhost:5432/tier0"))
    t0_disk: Path = field(default_factory=lambda: Path(_env("T0_DISK", "/srv/t0disk")))
    model_dir: Path = field(default_factory=lambda: Path(_env("MODEL_DIR", "/models")))
    detector_config: str | None = field(default_factory=lambda: os.environ.get("DETECTOR_CONFIG"))
    catalog_backend: str = field(default_factory=lambda: _env("CATALOG_BACKEND", "rucio"))
    rucio_scope: str = field(default_factory=lambda: _env("RUCIO_SCOPE", "data26_demo"))
    rucio_rse: str = field(default_factory=lambda: _env("RUCIO_RSE", "T0_DISK"))
    rule_lifetime_seconds: int = field(default_factory=lambda: int(_env("RULE_LIFETIME_SECONDS", str(7 * 86400))))
    poll_seconds: float = field(default_factory=lambda: float(_env("POLL_SECONDS", "1.0")))
    pending_timeout_minutes: float = field(default_factory=lambda: float(_env("PENDING_TIMEOUT_MINUTES", "60")))

    @property
    def catalog_settings(self) -> CatalogSettings:
        return CatalogSettings(self.rucio_scope, self.rucio_rse, self.rule_lifetime_seconds)

    def make_catalog(self) -> RucioCatalog:
        """`rucio` (default): the real Rucio client, configured through RUCIO_* env / rucio.cfg.
        `fake`: in-memory, per process — only for development without Rucio."""
        if self.catalog_backend == "fake":
            log.warning("CATALOG_BACKEND=fake: Rucio state is per process and not persistent")
            return FakeCatalog()
        if self.catalog_backend == "rucio":
            ensure_rucio_config()
            return RucioClientCatalog()
        raise ValueError(f"unknown CATALOG_BACKEND {self.catalog_backend!r}")


RUCIO_CONFIG_TEMPLATE = """[client]
rucio_host = {url}
auth_host = {auth_url}
account = {account}
auth_type = userpass
username = {username}
password = {password}
request_retries = 3
"""


def render_rucio_config(env: dict[str, str]) -> str | None:
    """rucio.cfg for the client from RUCIO_URL / RUCIO_ACCOUNT / RUCIO_USERNAME / RUCIO_PASSWORD
    (Secret / compose env); None when RUCIO_URL is not set."""
    url = env.get("RUCIO_URL")
    if not url:
        return None
    account = env.get("RUCIO_ACCOUNT", "tier0")
    return RUCIO_CONFIG_TEMPLATE.format(url=url, auth_url=env.get("RUCIO_AUTH_URL", url), account=account,
                                        username=env.get("RUCIO_USERNAME", account),
                                        password=env.get("RUCIO_PASSWORD", ""))


def ensure_rucio_config(path: Path = Path("/tmp/rucio.cfg")) -> None:
    """Writes a client config from the environment unless RUCIO_CONFIG already points to one."""
    if os.environ.get("RUCIO_CONFIG") and Path(os.environ["RUCIO_CONFIG"]).exists():
        return
    text = render_rucio_config(dict(os.environ))
    if text is None:
        return  # fall back to Rucio's own lookup (RUCIO_HOME, /opt/rucio/etc/rucio.cfg)
    path.write_text(text)
    path.chmod(0o600)
    os.environ["RUCIO_CONFIG"] = str(path)


def configure_logging() -> None:
    logging.basicConfig(level=_env("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
