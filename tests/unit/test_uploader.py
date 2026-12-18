"""The bash uploader against a stub ingest server."""

import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from services.common.detector import REPO_ROOT

UPLOADER = REPO_ROOT / "provisioning" / "modules" / "tier0daq" / "files" / "daq-uploader.sh"
pytestmark = pytest.mark.skipif(not shutil.which("curl"), reason="needs curl")


class StubIngest(BaseHTTPRequestHandler):
    status = 201
    received: list[str] = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        name = body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        type(self).received.append(name)
        self.send_response(type(self).status)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    StubIngest.status = 201
    StubIngest.received = []
    httpd = HTTPServer(("127.0.0.1", 0), StubIngest)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()


def run_once(server, tmp_path):
    env = os.environ | {"INGEST_URL": f"http://127.0.0.1:{server.server_port}/",
                        "OUTBOX": str(tmp_path / "outbox"), "SENT": str(tmp_path / "sent")}
    return subprocess.run(["bash", str(UPLOADER), "--once"], env=env, capture_output=True, text=True, timeout=30)


@pytest.fixture
def outbox(tmp_path):
    box = tmp_path / "outbox"
    box.mkdir()
    for name in ("run000001_lb0002.raw", "run000001_lb0001.raw", "run000001_lb0003.raw.tmp"):
        (box / name).write_bytes(b"x" * 10)
    return box


def test_ships_complete_files_in_order_and_moves_them(server, tmp_path, outbox):
    result = run_once(server, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert StubIngest.received == ["run000001_lb0001.raw", "run000001_lb0002.raw"]
    assert sorted(p.name for p in (tmp_path / "sent").iterdir()) == ["run000001_lb0001.raw", "run000001_lb0002.raw"]
    assert [p.name for p in outbox.iterdir()] == ["run000001_lb0003.raw.tmp"]  # still being written
    assert "sent run000001_lb0001.raw (HTTP 201)" in result.stdout


def test_duplicate_response_counts_as_shipped(server, tmp_path, outbox):
    StubIngest.status = 200
    assert run_once(server, tmp_path).returncode == 0
    assert len(list((tmp_path / "sent").iterdir())) == 2


def test_failures_keep_files_for_retry(server, tmp_path, outbox):
    StubIngest.status = 503
    result = run_once(server, tmp_path)
    assert result.returncode == 1
    assert StubIngest.received == ["run000001_lb0001.raw"]  # stops at the first failure to keep order
    assert len(list(outbox.glob("*.raw"))) == 2
    assert "failed run000001_lb0001.raw (HTTP 503)" in result.stdout
    StubIngest.status = 201
    assert run_once(server, tmp_path).returncode == 0
    assert not list(outbox.glob("*.raw"))


def test_unreachable_ingest(tmp_path, outbox):
    env = os.environ | {"INGEST_URL": "http://127.0.0.1:9", "OUTBOX": str(outbox), "SENT": str(tmp_path / "sent")}
    result = subprocess.run(["bash", str(UPLOADER), "--once"], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and "HTTP 000" in result.stdout


def test_requires_ingest_url(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "INGEST_URL"}
    result = subprocess.run(["bash", str(UPLOADER), "--once"], env=env, capture_output=True, text=True)
    assert result.returncode != 0 and "INGEST_URL" in result.stderr
