# Mini Tier-0 with toy reconstruction, Rucio and automated data-quality sign-off — specification

## 1. Goal

A small, laptop-friendly demo that mimics a slice of the ATLAS Tier-0 chain:

1. Real ATLAS Open Data events (reconstructed leptons) are downloaded once, offline.
2. A **C++ toy detector + DAQ emulator** replays them as a live stream at a configurable rate. For every
   event it **simulates pseudo-raw detector data** (tracker hits along helices, calorimeter cells, muon
   hits, noise), groups events into runs and luminosity blocks, and **injects detector faults** at hit level.
3. The emulator runs inside a **lightweight VM provisioned with OpenVox (Puppet)**.
4. Lumi-block files are shipped to a **Python processing pipeline on Kubernetes (kind)** that
   **reconstructs leptons from the hits**, computes monitoring histograms, scores each block with an
   **anomaly-detection model**, and drives a **run sign-off workflow**: clean runs are signed off
   automatically, flagged runs wait for manual approval on a small **web dashboard**.
5. Every lumi-block file is registered in **Rucio** (file DIDs collected into one dataset per run, with
   a rule on a Tier-0 disk RSE). Sign-off closes the run's dataset in Rucio.

Priorities: compact, simple, readable, well tested. Prefer boring, standard tools over clever ones.

The README must state the substitution plainly: Open Data reconstructed objects are the "truth" fed into a
toy detector; the toy detector's hits stand in for raw data; the worker's reconstruction is a simplified
stand-in for ATLAS reconstruction.

## 2. Constraints

- Weak laptop: whole demo (VM + kind + services + minimal Rucio) should fit in ~7 GB RAM and 2–4 CPU
  cores. Measure with `docker stats` and document actual usage in the README.
- Downloaded demo data: a few hundred MB by default, configurable up to ~2 GB.
- Raw data volume is generated on the fly (never pre-generated on disk) and is configurable via event size
  (noise level); default target ~20 kB/event. Disk use is bounded by the Rucio disk-buffer lifetime.
- No ROOT dependency in C++. Python reads ROOT files with `uproot`.
- Everything reproducible from a fresh clone with `make` targets; deterministic with a seed.
- Linux host assumed (should also work on macOS where Multipass and kind are available).

## 3. Architecture

```
[host, offline]  make data ──► data/pool/events.npy + events.parquet  (compact truth events)
                         │ (mounted into VM)
                         ▼
[VM, OpenVox-provisioned]
   daq-emulator (C++): sample event → toy detector sim → faults → lumi-block raw file
        ──► /var/daq/outbox/*.raw ──► uploader (systemd) ──HTTP──►
                                                                   │
[kind cluster]                                                     ▼
   ingest-api (FastAPI) ──► T0_DISK storage dir + Postgres (lumi_blocks table = work queue)
        └──► Rucio: register replica, attach to run dataset, add buffer rule
   dq-worker (N replicas) ──► reconstruction (hits → leptons) → features → model score → flag
   signoff-controller ──► per-run decision (auto / pending manual / timeout) ──► Rucio: close dataset
   trainer (k8s Job) ──► model artifact on PVC (versioned)
   dashboard (FastAPI + plain HTML/JS) ──► runs, blocks, scores, histograms, Rucio state, approve/reject

[docker compose next to kind, on the "kind" docker network]
   rucio-server + rucio-db (Postgres) + daemons (judge-evaluator, judge-cleaner, reaper)
   T0_DISK RSE = host directory /srv/t0disk, mounted into the kind node and the Rucio containers
```

A **local mode** (no VM, no kind) must exist for development and CI: emulator binary runs on the host
and services plus Rucio run via `docker compose`. The kind + VM path is the demo path.

## 4. Repository layout

```
.
├── Makefile
├── README.md                 # architecture diagram, quick start, results plots
├── formats/FORMAT.md         # binary formats: truth pool + raw lumi-block files (the C++/Python contract)
├── data_fetch/               # Python: pull + convert Open Data
├── daq_emulator/             # C++17, CMake: toy detector + DAQ emulator
├── provisioning/             # OpenVox manifests + Multipass cloud-init
├── rucio/                    # docker-compose for minimal Rucio, configs, bootstrap script
├── services/
│   ├── common/               # shared Python package: formats, reco, features, db, Rucio adapter
│   ├── ingest_api/
│   ├── dq_worker/
│   ├── signoff/
│   ├── trainer/
│   └── dashboard/
├── deploy/
│   ├── kind-config.yaml
│   └── k8s/                  # plain manifests (or a single kustomization), no Helm needed
├── docker-compose.yml        # local mode
└── tests/
    ├── integration/
    └── e2e/
```

## 5. Components

### 5.1 Data fetch (Python, offline)

- Use `atlasopenmagic` to locate files of the 13 TeV education release (2025), skim **2to4lep**
  (dilepton events give a Z peak). Fall back to direct URLs from the CERN Open Data portal if needed.
- Download only the first N files / until a size cap (`--max-mb`, default 300).
- Read with `uproot` + `awkward`; keep only lepton arrays (`lep_pt`, `lep_eta`, `lep_phi`, `lep_e`,
  `lep_type`, `lep_charge`), run/event numbers if present, optionally MET.
- Preselect: ≥ 2 leptons, |η| < 2.5. Cap leptons per event at 4.
- Outputs: `data/pool/events.parquet` (Python tests, reference) and `data/pool/events.npy` (compact
  fixed-size records in a NumPy `.npy` file, layout in `formats/FORMAT.md`).
- Unit tests: conversion on a tiny synthetic awkward array; binary round-trip.

### 5.2 Toy detector model (shared definition)

Geometry and constants live in one small config file (`formats/detector.yaml`) read by both C++ and Python,
so simulation and reconstruction agree.

- **Field**: solenoid, B = 2 T along z.
- **Tracker**: ~10 cylindrical barrel layers, radii ~0.05–1.0 m, acceptance |η| < 2.5. Hit = intersection
  of the particle's helix with the layer, smeared (σ_rφ ~ 15 µm, σ_z ~ 100 µm; configurable).
  Helix: transverse radius R [m] = pT [GeV] / (0.3 · B [T]), bending direction from charge;
  z from the polar angle (z = r · cot θ is sufficient at these momenta).
- **Calorimeter**: η–φ grid of cells (e.g. 0.05 × 0.05) at radius ~1.5 m. Electrons deposit their energy
  in a small cell cluster (e.g. 3 × 3) with Gaussian lateral spread and resolution ~10 %/√E ⊕ 1 %.
  Muons deposit a small fixed MIP-like energy.
- **Muon system**: 3 outer stations (~5–10 m); muons leave one smeared hit per station. Used for
  lepton identification.
- **Noise**: random tracker hits (label 0) and low-energy calorimeter cells per event; the noise level
  is the main knob for event size.
- Each hit carries a **hidden particle label** (index of the truth lepton, 0 for noise). Reconstruction
  uses it to group hits, which deliberately skips pattern recognition. Document this simplification.

### 5.3 DAQ emulator (C++17)

- CMake project; deps: test framework (GoogleTest or Catch2 via `FetchContent`), a YAML reader for
  `detector.yaml` (e.g. yaml-cpp via FetchContent) or a simple key=value variant of the config.
- Reads `events.npy` into memory; samples events (with replacement, seeded) and emits them at `--rate`
  events/s (token bucket; `--rate 0` = as fast as possible for tests).
- For each event: run the toy detector simulation (5.2), apply the block's fault (if any), append to the
  current lumi block.
- Groups events into lumi blocks (`--events-per-lb`, default 2000) and runs (`--lbs-per-run`, default 20).
- Writes each block atomically (`.raw.tmp` → fsync → rename to `run<R>_lb<L>.raw`) in the raw format
  (`formats/FORMAT.md`): block header (run, lb, n_events, detector config hash, emulator version), then per
  event: tracker hits (layer, x, y, z, label), calorimeter cells (ieta, iphi, energy), muon hits
  (station, x, y, z, label).
- **Fault injection at hit level**, per lumi block with configurable probability, one fault per block:
  - `dead_region`: drop tracker hits and calorimeter cells inside an η–φ window (window randomised).
  - `calo_scale`: scale calorimeter cell energies by `1 ± δ` (δ ~ 1–5 %) → shifts the electron energy scale.
  - `noise_burst`: add many extra noise hits and cells to a fraction of events.
  - optional `misalignment`: shift one tracker layer by a few hundred µm → biases track pT.
- Truth outputs (never read by the pipeline): `truth_faults.jsonl` (run, lb, fault, parameters) and an
  optional sampled `truth_events` file (truth leptons for a subset of events) for reconstruction validation.
- Reports stats to stdout (events/s, MB/s, blocks written).
- Unit tests: helix–layer intersection, curvature ↔ pT for both charges, calorimeter energy conservation
  (before smearing), each fault's effect on a hand-made event, pacing accuracy, block boundaries, atomic
  writes, deterministic output for a fixed seed, raw format write.

### 5.4 VM + OpenVox provisioning

- One very small VM: **Multipass** (Ubuntu minimal/cloud image), 1–2 vCPU (configurable; the simulation is
  CPU-bound, so vCPUs cap the achievable rate — a realistic bottleneck to show), 1 GB RAM, 10 GB disk.
  (Vagrant is an acceptable alternative.)
- cloud-init installs the **OpenVox agent** from the OpenVox package repository (check the current
  Vox Pupuli install docs), then runs **masterless** `puppet apply` on manifests synced from `provisioning/`.
- Manifests (module `tier0daq` + `site.pp`): packages (build-essential, cmake, curl), `daq` user,
  directories `/opt/daq`, `/var/daq/outbox`, `/var/daq/sent`, build/install the emulator from mounted
  source, `/etc/daq/emulator.conf` from a template (rate, seed, fault probabilities, noise level, ingest URL),
  systemd units `daq-emulator.service`, `daq-uploader.service`, and a cleanup timer for `sent/`.
- **Uploader**: bash + curl (or a tiny tool) that POSTs completed `.raw` files to the ingest API, moves them
  to `sent/` on HTTP 2xx, retries with backoff otherwise.
- Networking: kind exposes the ingest API on a host port via `extraPortMappings`; the VM reaches the host
  through the Multipass bridge address (configurable).
- Validate manifests (`puppet parser validate`, optionally `puppet-lint`) as a test step.
- Puppet configures the VM only; Kubernetes runs the services. No Puppet inside containers.

### 5.5 Processing pipeline (Python, Kubernetes)

Python 3.12, `python:3.12-slim` images, one shared `common` package. Dependencies: FastAPI, uvicorn,
SQLAlchemy (or psycopg), numpy, scikit-learn, pydantic, PyYAML, Rucio client. **No PyTorch.**

**Postgres** (single pod with a PVC) holds state:
- `runs(run, status, created_at, signed_off_at, signoff_mode)`; statuses
  `open → processing → auto_signed_off | pending_manual → approved | rejected`
- `lumi_blocks(run, lb, path, size_bytes, status, received_at, processed_at, reco_seconds, score, flagged,
  features_json, model_version, rucio_status)`
- `decisions(run, user, action, comment, at)`: audit log of manual actions

**ingest-api**
- `POST /blocks` (multipart): validates header (incl. detector config hash), stores the file at its
  deterministic path under T0_DISK, computes adler32 + size, registers it in Rucio (5.6), inserts a row
  `status='new'`. Idempotent on (run, lb), including the Rucio steps.
- If Rucio is unavailable: keep the file, `rucio_status='pending'`, retry in the background; processing must
  not block on Rucio.
- `GET /healthz`, `GET /metrics` (backlog, ingest rate, MB/s).

**dq-worker** (Deployment, scalable replicas, resource requests/limits set)
- Claims work with `SELECT … FOR UPDATE SKIP LOCKED`.
- **Reconstruction** (in `common/reco`, vectorised numpy):
  - group tracker hits by label; algebraic circle fit (e.g. Kåsa/Taubin, origin-constrained option) in the
    transverse plane → R → pT; φ from the tangent at the origin; charge from bending direction;
    η from a straight-line fit of z vs r.
  - electron ID: calorimeter cluster matched to the track's extrapolated η–φ; energy = cluster sum.
  - muon ID: track with matched muon-station hits; E from pT and η (massless).
  - output: reconstructed lepton list per event (same schema as the truth pool).
  - records reconstruction CPU time per block (`reco_seconds`).
  - **Optional speed-up**: if the load test shows reco as the bottleneck, move the fitter to a C++ extension
    (pybind11) behind the same Python interface and report the speed-up.
- **Features** per lumi block, from reconstructed leptons, normalised by event count:
  electron and muon η–φ occupancy histograms (e.g. 10 × 16), lepton pT spectrum (log bins), dilepton mass
  70–110 GeV histogram plus Z-peak position and width (Gaussian fit or robust median), lepton multiplicity,
  mean tracker hits per track and calorimeter noise level.
- Loads the current model, writes score, `flagged = score > threshold`, model version.

**trainer** (Kubernetes Job)
- Trains on **reference runs** produced by the emulator with all fault probabilities 0 ("certified good").
- Model A (default) `IsolationForest`; Model B small autoencoder via `MLPRegressor` (reconstruction error as
  score); baseline: χ² distance of each histogram to the reference mean.
- Threshold for a target false-positive rate on held-out reference blocks.
- Saves `model_vN.joblib` + `model_vN.json` (threshold, feature spec, metrics) on the PVC; workers pick up the
  newest version.
- Evaluation report against `truth_faults.jsonl`: recall per fault type and size, FPR, ROC curve PNG.

**signoff-controller**
- A run is complete when its last lumi block is processed (block count from config or an end-of-run marker).
- No flagged blocks → `auto_signed_off`; any flagged → `pending_manual`.
- On sign-off (auto, approve or reject): close the run's Rucio dataset and set dataset metadata
  (`dq_status`, `signoff_mode`). Raw data is never deleted on reject; it is only labelled.
- Optional timeout policy: `pending_manual` older than X minutes is highlighted as overdue.

**dashboard**
- FastAPI + Jinja server-rendered HTML + minimal vanilla JS; no frontend build step.
- Pages: run list with status colours; run detail with per-block scores, flags and Rucio state (dataset
  open/closed, rules and their state, replicas registered vs expected); block detail with histograms vs the
  reference (PNG or simple SVG/Canvas); approve/reject with a comment (written to `decisions`); ops view with
  backlog, ingest MB/s, reco CPU time per block and end-to-end latency.

### 5.6 Rucio (minimal)

- Docker compose in `rucio/`, official images (`rucio/rucio-server`, `rucio/rucio-daemons`,
  `rucio/rucio-clients`), versions pinned; own small Postgres container.
- Daemons: `judge-evaluator`, `judge-cleaner`, `reaper`. No FTS / conveyor.
- Joins the external docker network `kind`; pods reach the server by container name. `/srv/t0disk` is mounted
  into the kind node (`extraMounts`) and the Rucio daemons.
- Idempotent bootstrap (`make rucio`): account `tier0` (userpass, demo only), scope `data26_demo`, RSE `T0_DISK`
  (POSIX protocol on `/srv/t0disk`, deterministic paths), account quota.
- Naming: dataset per run `data26_demo:run<RRRRRR>.raw`; file per block `data26_demo:run<RRRRRR>_lb<LLLL>.raw`.
- Ingest per block (register in place, no copy): add replica on T0_DISK (adler32, size), attach to the run
  dataset (create on the run's first block); on dataset creation add rule `1 copy on T0_DISK` with a
  **disk-buffer lifetime** (configurable; e.g. 7 days nominal, short such as 2 h in `make demo` to bound disk use).
- All calls via a thin adapter in `common` (`RucioCatalog` interface + `FakeCatalog` for unit tests).
- Server URL / account / credentials from a Kubernetes Secret / ConfigMap; only documented dev defaults in the repo.

### 5.7 Kubernetes (kind)

- Single-node kind cluster (`deploy/kind-config.yaml`): port mappings for ingest and dashboard, `extraMounts`
  for `/srv/t0disk`.
- Plain manifests: Postgres (StatefulSet + PVC), ingest-api, dq-worker, dashboard, trainer Job, ConfigMaps
  (settings, `detector.yaml`), Secret (Rucio).
- Optional: HorizontalPodAutoscaler on dq-worker (needs metrics-server).
- Images built locally, loaded with `kind load docker-image`.

## 6. Make targets

| Target | Does |
|---|---|
| `make data` | fetch + convert Open Data into `data/pool/` (offline, once) |
| `make emulator` | build the C++ emulator and run its unit tests |
| `make rucio` | start minimal Rucio (docker compose) and run the bootstrap |
| `make vm` | create Multipass VM, run OpenVox provisioning |
| `make cluster` | create kind cluster, build + load images, apply manifests |
| `make train` | reference emulator pass (no faults), then trainer Job |
| `make demo` | start emulator in the VM with faults on; print dashboard URL |
| `make local` | local mode: docker compose (services + Rucio) + host-run emulator |
| `make test` | all unit tests (C++, Python, manifest lint) |
| `make e2e` | end-to-end test in local mode (optionally on kind) |
| `make load` | ramp rate (1×, 3×, 10×) and worker replicas; record backlog, latency, CPU; save plots |
| `make clean` | tear down VM, cluster, Rucio, generated data |

## 7. Testing

- **C++ unit tests**: see 5.3.
- **Simulation ↔ reconstruction closure** (key test): generate hits from known truth leptons with the C++
  simulation (or a Python reference implementation of the same model), reconstruct in Python, and assert
  pT resolution, η/φ bias and charge/ID efficiency within set tolerances; repeat with noise.
- **Fault visibility**: for each fault type, assert the expected change after reconstruction (lepton loss in
  the window, Z-peak shift ≈ δ for `calo_scale`, more hits/cells for `noise_burst`).
- **Python unit tests** (pytest): formats round-trip, feature extraction, threshold selection, sign-off state
  machine, idempotent ingest, work-queue claiming (two workers never take the same block; Postgres test
  container or `pytest-postgresql`).
- **Rucio adapter**: unit tests against `FakeCatalog`; integration tests against the minimal Rucio (replica
  with checksum, dataset create/attach, rule creation, idempotent re-registration, dataset close, retry after
  downtime).
- **Integration**: ingest-api + Postgres + worker + Rucio in docker compose with pre-generated blocks.
- **End-to-end**: emulator (rate 0, fixed seed, 3 runs × 20 blocks, known faults, small blocks for speed) →
  pipeline → assert every block processed, fault-free runs auto-signed-off, faulty runs `pending_manual`,
  recall ≥ threshold and FPR ≤ threshold, every block has a Rucio replica in its run dataset, signed-off runs
  have closed datasets.
- **CI** (GitHub Actions): C++ build + tests, pytest, manifest lint, local-mode e2e; kind e2e optional.

## 8. Results to show in README

1. Architecture diagram and the plain statement of what is real vs simulated.
2. Reconstruction validation: reco vs truth pT resolution, Z peak from truth vs reconstructed leptons.
3. Healthy vs faulty lumi blocks (Z peak shifted by `calo_scale`; η–φ hole from `dead_region`).
4. Detection table: recall per fault type vs size, FPR, ROC; IsolationForest vs autoencoder vs χ² baseline.
5. Load test: backlog and latency over time at 1×, 3×, 10× input, 1 vs N workers; reco CPU per block;
   optionally Python vs C++ fitter.
6. Dashboard screenshot (auto-signed-off and pending-manual runs, Rucio state).
7. Measured RAM/CPU usage of the whole setup.

## 9. Milestones (build in this order)

1. Data fetch + truth pool format + tests.
2. Toy detector model (`detector.yaml`, raw format) + C++ emulator with simulation, faults, pacing + tests.
3. Python reconstruction + closure tests; features, trainer and evaluation run offline on emulator output.
4. Minimal Rucio + bootstrap + `RucioCatalog` adapter + tests.
5. Services + Postgres + Rucio in local mode (docker compose) + integration and e2e tests.
6. kind deployment.
7. VM + OpenVox provisioning + uploader.
8. Dashboard polish, load test, optional C++ fitter, README results.

Milestones 1–5 are the minimum viable demo; 6–8 add the infrastructure story.

## 10. Non-goals (v1)

- No pattern recognition (hits carry their particle label), no forward/endcap geometry, no material effects.
- No FTS or multi-RSE replication (stretch: second RSE `T0_ARCHIVE` + FTS, archive rule at sign-off).
- No real authentication on the dashboard (single demo user; noted in the README).
- No GPU, no deep-learning frameworks, no Helm.
- No physics-grade calibration; the Z-peak fit is a monitoring feature.
