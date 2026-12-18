"""Thin file-catalog adapter: the only place that talks to Rucio.

`RucioCatalog` is the interface (a handful of idempotent Rucio primitives),
`RucioClientCatalog` implements it with the Rucio client, `FakeCatalog` in memory
for tests. `register_block` / `close_run_dataset` compose the primitives into the
Tier-0 workflow and are safe to retry after any partial failure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .naming import dataset_name, file_name


class CatalogError(RuntimeError):
    """The catalog is unavailable or refused the request; the caller retries later."""


@dataclass
class RuleInfo:
    rule_id: str
    rse_expression: str
    state: str
    expires_at: str | None = None


@dataclass
class DatasetInfo:
    scope: str
    name: str
    is_open: bool
    files: list[str]
    rules: list[RuleInfo]
    metadata: dict = field(default_factory=dict)


class RucioCatalog(Protocol):
    def add_replica(self, rse: str, scope: str, name: str, size: int, adler32: str) -> None: ...
    def add_dataset(self, scope: str, name: str) -> None: ...
    def add_rule(self, scope: str, name: str, rse_expression: str, lifetime_seconds: int | None) -> None: ...
    def attach(self, scope: str, dataset: str, names: list[str]) -> None: ...
    def close_dataset(self, scope: str, name: str) -> None: ...
    def set_metadata(self, scope: str, name: str, meta: dict) -> None: ...
    def dataset_info(self, scope: str, name: str) -> DatasetInfo | None: ...


@dataclass(frozen=True)
class CatalogSettings:
    scope: str = "data26_demo"
    rse: str = "T0_DISK"
    rule_lifetime_seconds: int | None = 7 * 24 * 3600


def register_block(catalog: RucioCatalog, settings: CatalogSettings, run: int, lb: int,
                   size: int, adler32: str) -> None:
    """Replica on the RSE (registered in place), run dataset with its buffer rule, attachment.

    Every step is idempotent, so re-running after a crash or an outage converges.
    """
    ds = dataset_name(run)
    catalog.add_replica(settings.rse, settings.scope, file_name(run, lb), size, adler32)
    catalog.add_dataset(settings.scope, ds)
    catalog.add_rule(settings.scope, ds, settings.rse, settings.rule_lifetime_seconds)
    catalog.attach(settings.scope, ds, [file_name(run, lb)])


def close_run_dataset(catalog: RucioCatalog, settings: CatalogSettings, run: int,
                      dq_status: str, signoff_mode: str) -> None:
    """Label the run's dataset with the sign-off outcome and close it. Data is never deleted here."""
    ds = dataset_name(run)
    catalog.set_metadata(settings.scope, ds, {"dq_status": dq_status, "signoff_mode": signoff_mode})
    catalog.close_dataset(settings.scope, ds)


class FakeCatalog:
    """In-memory catalog with Rucio's idempotency semantics and a switchable outage."""

    def __init__(self) -> None:
        self.available = True
        self.replicas: dict[tuple[str, str], dict] = {}
        self.datasets: dict[tuple[str, str], DatasetInfo] = {}
        self.calls: list[str] = []

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if not self.available:
            raise CatalogError("fake catalog is down")

    def add_replica(self, rse, scope, name, size, adler32):
        self._call("add_replica")
        existing = self.replicas.get((scope, name))
        if existing and (existing["size"], existing["adler32"]) != (size, adler32):
            raise CatalogError(f"{scope}:{name} already registered with a different checksum")
        self.replicas[(scope, name)] = {"rse": rse, "size": size, "adler32": adler32}

    def add_dataset(self, scope, name):
        self._call("add_dataset")
        self.datasets.setdefault((scope, name), DatasetInfo(scope, name, True, [], []))

    def add_rule(self, scope, name, rse_expression, lifetime_seconds):
        self._call("add_rule")
        ds = self._dataset(scope, name)
        if not any(r.rse_expression == rse_expression for r in ds.rules):
            expires = None if lifetime_seconds is None else f"+{lifetime_seconds}s"
            ds.rules.append(RuleInfo(f"rule-{len(ds.rules) + 1}", rse_expression, "OK", expires))

    def attach(self, scope, dataset, names):
        self._call("attach")
        ds = self._dataset(scope, dataset)
        for name in names:
            if (scope, name) not in self.replicas:
                raise CatalogError(f"{scope}:{name} has no replica")
            if name not in ds.files:
                if not ds.is_open:
                    raise CatalogError(f"{scope}:{dataset} is closed")
                ds.files.append(name)

    def close_dataset(self, scope, name):
        self._call("close_dataset")
        self._dataset(scope, name).is_open = False

    def set_metadata(self, scope, name, meta):
        self._call("set_metadata")
        self._dataset(scope, name).metadata.update(meta)

    def dataset_info(self, scope, name):
        self._call("dataset_info")
        return self.datasets.get((scope, name))

    def _dataset(self, scope, name) -> DatasetInfo:
        try:
            return self.datasets[(scope, name)]
        except KeyError:
            raise CatalogError(f"no dataset {scope}:{name}") from None


class RucioClientCatalog:
    """RucioCatalog on top of the official Rucio client (installed with the `rucio` extra).

    The client is created lazily on first use: constructing it authenticates against the
    server, and a service must start (and keep ingesting) while Rucio is down.
    """

    # Rucio raises these when the thing already exists: success for an idempotent call.
    _ALREADY_DONE = frozenset({"Duplicate", "DataIdentifierAlreadyExists", "FileAlreadyExists",
                               "DuplicateRule", "DuplicateContent"})

    def __init__(self, client=None, account: str | None = None) -> None:
        self._client = client
        self._account = account

    def _get_client(self):
        if self._client is None:
            from rucio.client import Client
            self._client = Client()
        return self._client

    def _call(self, what: str, fn, ok: frozenset[str] = _ALREADY_DONE):
        """Runs fn(client); 'already done' errors count as success, the rest become CatalogError."""
        try:
            return fn(self._get_client())
        except Exception as exc:  # noqa: BLE001 - every client error is classified here
            if type(exc).__name__ in ok:
                return None
            raise CatalogError(f"{what}: {type(exc).__name__}: {exc}") from exc

    def add_replica(self, rse, scope, name, size, adler32):
        self._call("add_replica", lambda c: c.add_replica(rse, scope, name, size, adler32))

    def add_dataset(self, scope, name):
        self._call("add_dataset", lambda c: c.add_dataset(scope, name))

    def add_rule(self, scope, name, rse_expression, lifetime_seconds):
        self._call("add_rule", lambda c: c.add_replication_rule(
            dids=[{"scope": scope, "name": name}], copies=1, rse_expression=rse_expression,
            lifetime=lifetime_seconds, account=self._account or c.account))

    def attach(self, scope, dataset, names):
        dids = [{"scope": scope, "name": n} for n in names]
        self._call("attach", lambda c: c.attach_dids(scope, dataset, dids))

    def close_dataset(self, scope, name):
        # Closing an already closed dataset is "unsupported" in Rucio: fine for us.
        self._call("close_dataset", lambda c: c.close(scope, name), ok=self._ALREADY_DONE | {"UnsupportedOperation"})

    def set_metadata(self, scope, name, meta):
        self._call("set_metadata", lambda c: c.set_metadata_bulk(scope, name, meta))

    def dataset_info(self, scope, name):
        did = self._call("get_did", lambda c: c.get_did(scope, name), ok=frozenset({"DataIdentifierNotFound"}))
        if did is None:
            return None
        files = self._call("list_files", lambda c: [f["name"] for f in c.list_files(scope, name)])
        rules = self._call("list_did_rules", lambda c: list(c.list_did_rules(scope, name)))
        meta = self._call("get_metadata", lambda c: c.get_metadata(scope, name, plugin="JSON")) or {}
        return DatasetInfo(
            scope, name, bool(did.get("open")), files,
            [RuleInfo(r["id"], r["rse_expression"], r["state"],
                      str(r["expires_at"]) if r.get("expires_at") else None) for r in rules],
            meta)
