import pytest

from services.common.catalog import (
    CatalogError,
    CatalogSettings,
    FakeCatalog,
    RucioClientCatalog,
    close_run_dataset,
    register_block,
)

SETTINGS = CatalogSettings(scope="data26_demo", rse="T0_DISK", rule_lifetime_seconds=7200)


def dataset(cat, run=1):
    return cat.dataset_info("data26_demo", f"run{run:06d}.raw")


def test_register_block_creates_replica_dataset_rule_and_attachment():
    cat = FakeCatalog()
    register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    register_block(cat, SETTINGS, 1, 2, 200, "0000beef")
    ds = dataset(cat)
    assert ds.is_open and ds.files == ["run000001_lb0001.raw", "run000001_lb0002.raw"]
    assert len(ds.rules) == 1 and ds.rules[0].rse_expression == "T0_DISK"
    assert ds.rules[0].expires_at == "+7200s"
    assert cat.replicas[("data26_demo", "run000001_lb0002.raw")] == {"rse": "T0_DISK", "size": 200,
                                                                    "adler32": "0000beef"}


def test_registration_is_idempotent():
    cat = FakeCatalog()
    for _ in range(3):
        register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    ds = dataset(cat)
    assert ds.files == ["run000001_lb0001.raw"] and len(ds.rules) == 1 and len(cat.replicas) == 1


def test_conflicting_checksum_is_an_error():
    cat = FakeCatalog()
    register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    with pytest.raises(CatalogError, match="checksum"):
        register_block(cat, SETTINGS, 1, 1, 100, "ffffffff")


def test_partial_failure_converges_on_retry():
    cat = FakeCatalog()
    cat.add_replica("T0_DISK", "data26_demo", "run000001_lb0001.raw", 100, "0000abcd")  # crashed after this
    register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    assert dataset(cat).files == ["run000001_lb0001.raw"] and len(dataset(cat).rules) == 1


def test_outage_raises_and_recovers():
    cat = FakeCatalog()
    cat.available = False
    with pytest.raises(CatalogError):
        register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    cat.available = True
    register_block(cat, SETTINGS, 1, 1, 100, "0000abcd")
    assert dataset(cat).files == ["run000001_lb0001.raw"]


def test_close_labels_and_closes_the_dataset_idempotently():
    cat = FakeCatalog()
    register_block(cat, SETTINGS, 5, 1, 100, "0000abcd")
    close_run_dataset(cat, SETTINGS, 5, "bad", "manual")
    close_run_dataset(cat, SETTINGS, 5, "bad", "manual")
    ds = dataset(cat, 5)
    assert not ds.is_open and ds.metadata == {"dq_status": "bad", "signoff_mode": "manual"}
    assert cat.replicas  # nothing is deleted
    with pytest.raises(CatalogError, match="closed"):
        register_block(cat, SETTINGS, 5, 2, 100, "00000001")


def test_attach_requires_a_replica_and_dataset():
    cat = FakeCatalog()
    with pytest.raises(CatalogError):
        cat.attach("data26_demo", "missing.raw", ["x"])
    cat.add_dataset("data26_demo", "d")
    with pytest.raises(CatalogError, match="no replica"):
        cat.attach("data26_demo", "d", ["x"])
    assert cat.dataset_info("data26_demo", "nothing") is None


# ------------------------------------------------- RucioClientCatalog with a stub client

class Duplicate(Exception):
    pass


class DuplicateRule(Exception):
    pass


class UnsupportedOperation(Exception):
    pass


class DataIdentifierNotFound(Exception):
    pass


class CannotAuthenticate(Exception):
    pass


class StubClient:
    account = "tier0"

    def __init__(self, fail_with=None):
        self.fail_with = fail_with
        self.calls = []

    def _maybe_fail(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if self.fail_with:
            raise self.fail_with

    def add_replica(self, *a, **k): self._maybe_fail("add_replica", *a, **k)
    def add_dataset(self, *a, **k): self._maybe_fail("add_dataset", *a, **k)
    def add_replication_rule(self, *a, **k): self._maybe_fail("add_replication_rule", *a, **k)
    def attach_dids(self, *a, **k): self._maybe_fail("attach_dids", *a, **k)
    def close(self, *a, **k): self._maybe_fail("close", *a, **k)
    def set_metadata_bulk(self, *a, **k): self._maybe_fail("set_metadata_bulk", *a, **k)

    def get_did(self, scope, name):
        self._maybe_fail("get_did", scope, name)
        return {"open": False}

    def list_files(self, scope, name):
        return iter([{"name": "run000001_lb0001.raw"}])

    def list_did_rules(self, scope, name):
        return iter([{"id": "abc123", "rse_expression": "T0_DISK", "state": "OK", "expires_at": None}])

    def get_metadata(self, scope, name, plugin):
        return {"dq_status": "good"}


def test_client_catalog_passes_the_right_arguments():
    client = StubClient()
    register_block(RucioClientCatalog(client), SETTINGS, 1, 2, 300, "0000abcd")
    names = [c[0] for c in client.calls]
    assert names == ["add_replica", "add_dataset", "add_replication_rule", "attach_dids"]
    assert client.calls[0][1] == ("T0_DISK", "data26_demo", "run000001_lb0002.raw", 300, "0000abcd")
    rule = client.calls[2][2]
    assert rule["rse_expression"] == "T0_DISK" and rule["lifetime"] == 7200 and rule["account"] == "tier0"
    assert rule["dids"] == [{"scope": "data26_demo", "name": "run000001.raw"}]


@pytest.mark.parametrize("exc", [Duplicate("x"), DuplicateRule("x")])
def test_client_catalog_treats_already_exists_as_success(exc):
    register_block(RucioClientCatalog(StubClient(fail_with=exc)), SETTINGS, 1, 1, 1, "00000001")


def test_client_catalog_maps_other_errors_to_catalog_error():
    with pytest.raises(CatalogError, match="CannotAuthenticate"):
        register_block(RucioClientCatalog(StubClient(fail_with=CannotAuthenticate("no"))), SETTINGS, 1, 1, 1, "x")
    with pytest.raises(CatalogError):
        RucioClientCatalog(StubClient(fail_with=ConnectionError("down"))).add_dataset("s", "d")


def test_unsupported_operation_is_only_ok_for_closing():
    cat = RucioClientCatalog(StubClient(fail_with=UnsupportedOperation("closed")))
    cat.close_dataset("s", "d")  # already closed: fine
    with pytest.raises(CatalogError):
        cat.attach("s", "d", ["f"])  # attaching to a closed dataset must not be silently ignored


def test_client_catalog_dataset_info():
    info = RucioClientCatalog(StubClient()).dataset_info("data26_demo", "run000001.raw")
    assert not info.is_open and info.files == ["run000001_lb0001.raw"]
    assert info.rules[0].state == "OK" and info.metadata == {"dq_status": "good"}
    missing = RucioClientCatalog(StubClient(fail_with=DataIdentifierNotFound("no")))
    assert missing.dataset_info("s", "d") is None


def test_client_is_created_lazily_and_construction_errors_are_catalog_errors(monkeypatch):
    cat = RucioClientCatalog()  # must not contact anything yet

    def failing_client(self):
        raise CannotAuthenticate("server down")

    monkeypatch.setattr(RucioClientCatalog, "_get_client", failing_client)
    with pytest.raises(CatalogError, match="CannotAuthenticate"):
        cat.add_dataset("s", "d")


def test_real_client_against_an_unreachable_server(monkeypatch, tmp_path):
    pytest.importorskip("rucio.client")
    cfg = tmp_path / "rucio.cfg"
    cfg.write_text("[client]\nrucio_host = http://127.0.0.1:9\nauth_host = http://127.0.0.1:9\n"
                   "account = tier0\nauth_type = userpass\nusername = tier0\npassword = x\n"
                   "request_retries = 0\n")
    monkeypatch.setenv("RUCIO_CONFIG", str(cfg))
    cat = RucioClientCatalog()
    with pytest.raises(CatalogError):
        cat.add_dataset("data26_demo", "run000001.raw")
