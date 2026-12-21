"""Static checks that keep the compose files and the code base consistent."""

import importlib
import re

import pytest
import yaml

from services.common.detector import REPO_ROOT


def check_command(command):
    """The module or ASGI app a container command starts must exist."""
    if command[0] == "uvicorn":
        module, attr = command[1].split(":")
        assert hasattr(importlib.import_module(module), attr), command
    elif command[:2] == ["python", "-m"]:
        assert hasattr(importlib.import_module(command[2]), "main"), command


# ---------------------------------------------------------------- docker compose

@pytest.mark.parametrize("path", ["docker-compose.yml", "rucio/docker-compose.yml"])
def test_compose_files_parse_and_pin_images(path):
    compose = yaml.safe_load((REPO_ROOT / path).read_text())
    for name, svc in compose["services"].items():
        image = svc.get("image", "")
        assert ":" in image and not image.endswith(":latest"), f"{name}: unpinned image {image!r}"


def test_compose_services_start_existing_entry_points():
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())
    for name in ("ingest-api", "dq-worker", "signoff", "dashboard", "trainer"):
        check_command(compose["services"][name]["command"])


def test_rucio_versions_match_the_client_library():
    compose = (REPO_ROOT / "rucio" / "docker-compose.yml").read_text()
    versions = set(re.findall(r"rucio/rucio-[a-z]+:release-([\d.]+)", compose))
    assert len(versions) == 1
    pyproject = (REPO_ROOT / "pyproject.toml").read_text()
    assert f"rucio-clients=={versions.pop()}" in pyproject
