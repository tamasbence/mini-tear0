"""Static checks that keep manifests, compose files and the code base consistent."""

import importlib
import re

import pytest
import yaml

from services.common.detector import REPO_ROOT

K8S = REPO_ROOT / "deploy" / "k8s"


def load_all(path):
    return [d for d in yaml.safe_load_all(path.read_text()) if d]


def k8s_documents():
    return [d for p in sorted(K8S.glob("*.yaml")) if p.name != "kustomization.yaml" for d in load_all(p)]


def containers(doc):
    spec = doc["spec"]["template"]["spec"] if doc["kind"] in ("Deployment", "StatefulSet", "Job") else None
    return spec["containers"] if spec else []


def check_command(command):
    """The module or ASGI app a container command starts must exist."""
    if command[0] == "uvicorn":
        module, attr = command[1].split(":")
        assert hasattr(importlib.import_module(module), attr), command
    elif command[:2] == ["python", "-m"]:
        assert hasattr(importlib.import_module(command[2]), "main"), command


# ---------------------------------------------------------------- Kubernetes

def test_kustomization_lists_existing_files():
    kustomization = yaml.safe_load((K8S / "kustomization.yaml").read_text())
    for resource in kustomization["resources"]:
        assert (K8S / resource).exists(), resource
    for generator in kustomization["configMapGenerator"]:
        for entry in generator.get("files", []):
            assert (K8S / entry.split("=")[-1]).resolve().exists(), entry


def test_every_workload_sets_resources_and_runs_an_existing_entry_point():
    workloads = [d for d in k8s_documents() if containers(d)]
    assert {d["metadata"]["name"] for d in workloads} >= {"ingest-api", "dq-worker", "signoff", "dashboard",
                                                           "trainer", "postgres"}
    for doc in workloads:
        for c in containers(doc):
            assert "limits" in c["resources"] and "requests" in c["resources"], doc["metadata"]["name"]
            if c["image"] == "mini-tier0:dev":
                assert c["imagePullPolicy"] == "IfNotPresent"  # loaded with `kind load docker-image`
                check_command(c["command"])


def test_node_ports_match_kind_port_mappings():
    kind = yaml.safe_load((REPO_ROOT / "deploy" / "kind-config.yaml").read_text())
    mapped = {m["containerPort"]: m["hostPort"] for m in kind["nodes"][0]["extraPortMappings"]}
    node_ports = {p["nodePort"]: d["metadata"]["name"] for d in k8s_documents() if d["kind"] == "Service"
                  for p in d["spec"]["ports"] if "nodePort" in p}
    assert node_ports == {30800: "ingest-api", 30880: "dashboard"}
    assert set(node_ports) <= set(mapped)
    assert kind["nodes"][0]["extraMounts"][0]["containerPath"] == "/srv/t0disk"


def test_settings_configmap_matches_what_the_services_read():
    literals = yaml.safe_load((K8S / "kustomization.yaml").read_text())["configMapGenerator"][0]["literals"]
    keys = {item.split("=", 1)[0] for item in literals}
    source = (REPO_ROOT / "services" / "common" / "settings.py").read_text()
    read = set(re.findall(r'"([A-Z][A-Z0-9_]+)"', source))
    assert keys <= read | {"DETECTOR_CONFIG"}, keys - read


def test_trainer_job_reads_where_make_train_writes():
    job = load_all(K8S / "trainer-job.yaml")[0]
    command = job["spec"]["template"]["spec"]["containers"][0]["command"]
    assert "/srv/t0disk/training/reference.jsonl" in command
    makefile = (REPO_ROOT / "Makefile").read_text()
    assert "TRAINING     := $(T0_DISK_HOST)/training" in makefile
    assert "--out $(TRAINING)/reference.jsonl" in makefile
    assert "/srv/t0disk" in (REPO_ROOT / "deploy" / "kind-config.yaml").read_text()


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
