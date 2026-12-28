"""Static checks that keep manifests, compose files, Puppet code and the code base consistent."""

import importlib
import re
import shutil
import subprocess

import pytest
import yaml

from services.common.detector import REPO_ROOT

K8S = REPO_ROOT / "deploy" / "k8s"
PUPPET = REPO_ROOT / "provisioning"
MODULE = PUPPET / "modules" / "tier0daq"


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


# ---------------------------------------------------------------- OpenVox / Puppet

def test_every_template_used_by_the_module_exists():
    init = (MODULE / "manifests" / "init.pp").read_text()
    for template in re.findall(r"epp\('tier0daq/([^']+)'", init):
        assert (MODULE / "templates" / template).exists(), template
    for source in re.findall(r"puppet:///modules/tier0daq/([^']+)'", init):
        assert (MODULE / "files" / source).exists(), source


def test_site_manifest_uses_only_core_functions():
    site = (PUPPET / "manifests" / "site.pp").read_text()
    for stdlib_function in ("pick(", "str2bool(", "merge("):
        assert stdlib_function not in site


@pytest.mark.skipif(not shutil.which("puppet"), reason="puppet/openvox not installed")
def test_puppet_parser_validate():
    files = [*PUPPET.rglob("*.pp")]
    subprocess.run(["puppet", "parser", "validate", *map(str, files)], check=True)
    for template in (MODULE / "templates").glob("*.epp"):
        subprocess.run(["puppet", "epp", "validate", str(template)], check=True)


def render_epp(path, values):
    """Good-enough EPP rendering for templates that only interpolate parameters."""
    text = re.sub(r"<%- \|.*?\| -%>\n", "", path.read_text(), flags=re.S)
    return re.sub(r"<%= \$(\w+) %>", lambda m: str(values[m.group(1)]), text)


@pytest.mark.emulator
def test_rendered_emulator_conf_is_accepted_by_the_emulator(emulator, pool_path, tmp_path):
    source = tmp_path / "src"
    (source / "data" / "pool").mkdir(parents=True)
    (source / "formats").mkdir()
    shutil.copy(pool_path, source / "data" / "pool" / "events.npy")
    shutil.copy(REPO_ROOT / "formats" / "detector.yaml", source / "formats")
    conf = render_epp(MODULE / "templates" / "emulator.conf.epp", {
        "source_dir": source, "rate": 0, "seed": 3, "fault_prob": 0.5, "faults": "calo_scale",
        "noise_scale": 0.1, "events_per_lb": 5, "lbs_per_run": 2, "first_run": 4})
    conf = conf.replace("/var/daq/outbox", str(tmp_path)).replace("/var/daq/truth", str(tmp_path))
    (tmp_path / "emulator.conf").write_text(conf)
    subprocess.run([str(emulator), "--config", str(tmp_path / "emulator.conf"), "--max-blocks", "1", "--quiet"],
                   check=True, capture_output=True)
    assert (tmp_path / "run000004_lb0001.raw").exists()


def test_pods_of_the_service_image_run_as_the_image_user_with_fs_group():
    for doc in k8s_documents():
        if any(c["image"] == "mini-tier0:dev" for c in containers(doc)) and doc["metadata"]["name"] != "signoff":
            ctx = doc["spec"]["template"]["spec"].get("securityContext", {})
            assert ctx.get("fsGroup") == 1000, doc["metadata"]["name"]


def test_image_prepares_a_writable_models_directory():
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    assert "chown 1000:1000 /models" in dockerfile and "USER 1000" in dockerfile
