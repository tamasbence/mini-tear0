# Mini Tier-0: toy reconstruction, Rucio and automated data-quality sign-off

A small, laptop-sized imitation of a slice of the ATLAS Tier-0 chain: a C++ toy detector + DAQ
emulator streams lumi-block files, a Python pipeline on Kubernetes reconstructs leptons from
the hits, scores every block with an anomaly-detection model and signs runs off automatically
(or asks a human), while every file is catalogued in Rucio.

## What is real and what is simulated

- **Real:** the input events. ATLAS Open Data (13 TeV education release 2025, `2to4lep` skim)
  supplies *reconstructed* leptons (pT, η, φ, E, flavour, charge).
- **Simulated:** everything after that. The Open Data leptons are used as the **"truth"** fed
  into a **toy detector**: a 2 T solenoid, 10 barrel tracker layers, an η–φ calorimeter grid and 3 muon
  stations. The toy detector's **hits stand in for raw data**.
- **Simplified:** the pipeline's **reconstruction is a stand-in for ATLAS reconstruction**. Every
  hit carries a hidden label naming the lepton that made it, so tracks are found by grouping
  labels: there is **no pattern recognition**. Track fits, calorimeter clustering and lepton
  identification are real (if simple) algorithms. There are no material effects and no endcaps.
- **Faults** (dead region, calorimeter scale, noise burst, tracker misalignment) are injected
  at hit level in the emulator. The pipeline never sees the truth record of which fault was
  injected; that record is only used to evaluate it.

## Data source and licence

ATLAS collaboration (2025). *ATLAS ROOT ntuple format Run 2 2015+2016 proton-proton collision data
beta release, 2to4lep skim.* CERN Open Data Portal.
[DOI:10.7483/OPENDATA.ATLAS.ZXYW.FXJO](https://doi.org/10.7483/OPENDATA.ATLAS.ZXYW.FXJO)

The data is released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). We acknowledge
the ATLAS collaboration for providing it. Neither ATLAS nor CERN endorses this project.

## Architecture

```
[host, offline]  make data ──► data/pool/events.npy + events.parquet  (Open Data leptons = "truth")
                         │ (mounted into the VM)
                         ▼
[VM, OpenVox-provisioned]                                       provisioning/
   daq-emulator (C++): sample event → toy detector sim → fault → lumi-block raw file
        ──► /var/daq/outbox/*.raw ──► daq-uploader (systemd, bash + curl) ──HTTP──►
                                                                     │
[kind cluster]                                                       ▼            deploy/
   ingest-api (FastAPI) ──► T0_DISK (deterministic path) + Postgres lumi_blocks (= work queue)
        └──► Rucio: replica (adler32, size) → run dataset (+ buffer rule) → attach
   dq-worker ×N ──► reconstruction (hits → leptons) → features → model score → flag
   signoff-controller ──► auto_signed_off | pending_manual ──► Rucio: label + close dataset
   trainer (Job) ──► model_vN.joblib + model_vN.json on a PVC
   dashboard (FastAPI + Jinja) ──► runs, blocks, histograms vs reference, Rucio state, approve/reject

[docker compose on the "kind" network]                                          rucio/
   rucio-server + rucio-db + judge-evaluator + judge-cleaner + reaper
   T0_DISK RSE = host dir mounted into the kind node and the reaper
```

**Local mode** (no VM, no kind) runs the same services with `docker compose` and the emulator
on the host. It is used for development, CI and the end-to-end test.

## Quick start

Requirements: Linux (or macOS with Multipass and kind), Docker, Python 3.12, a C++17 compiler;
Multipass, kind and kubectl for the full demo.

```bash
make venv emulator          # Python env (+ cmake), build the C++ emulator, run its 72 unit tests
make data                   # ~250 MB Open Data download -> data/pool/ (or: make data-synthetic)
make test                   # C++ + Python unit and integration tests + manifest checks
make e2e                    # end-to-end: emulator -> ingest -> worker -> sign-off -> dashboard API

# Local mode (services + Rucio in docker compose, emulator on the host)
make local                  # then open http://localhost:8080

# Full demo: kind + VM
make rucio MODE=kind        # minimal Rucio on the "kind" network, bootstrap
make cluster                # kind cluster, image, manifests
make vm                     # Multipass VM, OpenVox (masterless puppet apply)
make train MODE=kind        # reference pass (no faults) + evaluation pass + trainer Job
make demo                   # start the emulator in the VM with faults on
make load MODE=kind         # 1x / 3x / 10x input with 1 and N workers -> results/load/
make clean
```

All targets are deterministic for a fixed `SEED`. The demo knobs are `RATE`, `FAULT_PROB`,
`RULE_LIFETIME` (Rucio disk-buffer lifetime, 30 min in the demo) and `EVENTS_PER_LB`.

## Components

| Path | What |
|---|---|
| `formats/` | `FORMAT.md` (truth pool + raw lumi-block binary formats, the C++/Python contract), `detector.yaml` (geometry shared by simulation and reconstruction; its FNV-1a hash is in every block header) |
| `data_fetch/` | Open Data → truth pool: `atlasopenmagic` file lookup, size-capped resumable download, `uproot`/`awkward` conversion, |η| < 2.5, ≥ 2 leptons, ΔR < 0.2 overlap removal, ≤ 4 leptons; synthetic Z generator for tests |
| `daq_emulator/` | C++17, no ROOT: helix–layer intersection, calorimeter showers (3×3, Gaussian lateral profile, 10 %/√E ⊕ 1 %), muon stations, noise, four hit-level faults, token-bucket pacing, runs/lumi blocks, atomic `.tmp → fsync → rename` writes, truth side-files. GoogleTest via FetchContent |
| `services/common/` | formats, vectorised reconstruction (`reco/`), features, models + versioned store, SQLAlchemy state + `SKIP LOCKED` queue, sign-off state machine, Rucio adapter (`RucioCatalog`, `RucioClientCatalog`, `FakeCatalog`), settings |
| `services/ingest_api/` | `POST /blocks` (validate header, trailer and detector hash; store at the Rucio deterministic path; adler32; idempotent on (run, lb); Rucio outage → `pending` + background retry), `/healthz`, `/metrics` |
| `services/dq_worker/` | claim → reconstruct → features → score → flag; waits for a model, hot-reloads new versions, requeues stale claims |
| `services/signoff/` | automatic transitions; closes and labels the Rucio dataset once all files are registered; manual decisions with audit log |
| `services/trainer/` | streams emulator blocks into a features dataset (disk stays at a few blocks), trains IsolationForest / autoencoder / χ², picks the threshold on held-out good runs, evaluates against truth, ROC |
| `services/dashboard/` | server-rendered pages + JSON API, SVG histograms vs reference, approve/reject, ops view |
| `rucio/` | pinned `release-42.1.0` images, idempotent `bootstrap.sh` (account, scope, POSIX RSE, limits) |
| `deploy/` | kind config (port mappings, `/srv/t0disk` mount), plain manifests via one kustomization, trainer Job, optional HPA |
| `provisioning/` | cloud-init (installs the OpenVox agent from apt.voxpupuli.org), module `tier0daq` (packages, user, dirs, build, `emulator.conf` template, systemd units, cleanup timer), uploader |
| `scripts/` | `load_test.py` (`make load`), `make_results.py` (the figures below) |

### Reconstruction (in `services/common/reco`, vectorised over a whole lumi block)

Tracker hits are grouped by (event, label). An origin-constrained algebraic (Kåsa) circle fit
gives R → pT = 0.3·B·R, φ₀ from the tangent at the origin and the charge from the bending
direction. A straight-line fit of z against r gives η. Electrons are tracks whose 3×3 calorimeter
window around the extrapolated impact point holds at least half the track momentum (E = cluster
sum). Muons are tracks with hits in at least 2 muon stations (E from pT and η). Reconstruction
takes about 0.1 s of CPU per 2000-event block, so the optional pybind11 fitter was not needed.

### Features and models

Per lumi block, normalised per event: electron and muon η–φ occupancy (10 × 16), electron and
muon pT spectra (log bins), dilepton mass 70–110 GeV (best same-flavour opposite-charge pair),
lepton multiplicity, Z→ee and Z→μμ peak position and width (iterated windowed mean), muon
⟨q/pT⟩ (a sagitta-bias monitor), hits per track, noise hits per event, calorimeter cells per
event and noise level.

- **χ² baseline:** χ²/ndf of every histogram and scalar against the reference mean; score = worst one.
- **IsolationForest (default):** run on the order statistics of those per-histogram deviations
  (largest, 2nd, 3rd, mean). Run on the raw ~360 bins it was poor (AUC 0.72): random splits
  rarely pick the few bins that matter, and features that are constant in good blocks can never
  be split on.
- **Autoencoder:** `MLPRegressor` (32-8-32), score = reconstruction error.
- **Threshold:** the (1 − target FPR) quantile of held-out good runs, optionally plus a
  safety margin of `THRESHOLD_MARGIN` × (quantile − median). The margin defaults to 0; see the
  note under the detection results.

## Results

All numbers come from the real Open Data pool (443k events after selection) and the
default detector (≈ 19 kB/event, 2000 events per lumi block). Reproduce them with
`python scripts/make_results.py` and `make train`.

### 1. Reconstruction validation

![reconstruction validation](docs/img/reco_validation.png)

Over 12,099 truth leptons (3 blocks, every event sampled): reconstruction efficiency, charge
and identification are all 100 %. pT resolution is **0.27 %** for muons (track) and **2.16 %**
for electrons (calorimeter), with biases of −0.00 % and +0.12 %. The Z peak from reconstructed
leptons matches the peak from the truth leptons of the same events.

### 2. Healthy vs faulty lumi blocks

![faults](docs/img/faults.png)

Left: one lumi block with `calo_scale` δ = −1.2 %. Its Z→ee peak moves from 90.36 to 89.28 GeV
(**−1.20 %**, i.e. ≈ δ), while Z→μμ is unchanged because muons do not use the calorimeter.
Right: `dead_region`. The lepton occupancy ratio faulty / healthy is empty exactly inside the
injected η–φ window (dashed). `noise_burst` raises the noise-hit and cell counts by
1 + fraction·(multiplier − 1). `misalignment` (one layer rotated by 200–500 µm in r-φ) shifts
q/pT by a constant, which shows up in the muon ⟨q/pT⟩ monitor. All four signatures are asserted
in `tests/unit/test_fault_visibility.py`.

### 3. Detection (held-out good runs + evaluation runs with 50 % fault probability)

10 reference runs × 20 blocks for training (3 runs held out) plus 10 evaluation runs with a 50 %
fault probability per block (96 faulty blocks, 104 + 60 good ones). Target FPR 1 %:

| model | FPR | recall | AUC | dead_region | calo_scale | noise_burst | misalignment |
|---|---|---|---|---|---|---|---|
| **IsolationForest** (default) | 0.006 | 0.917 | 0.977 | 1.00 | 1.00 | 1.00 | 0.56 |
| autoencoder (MLP 32-8-32) | 0.006 | 0.844 | 0.960 | 1.00 | 0.96 | 1.00 | 0.22 |
| χ² baseline | 0.012 | 0.938 | 0.976 | 1.00 | 1.00 | 1.00 | 0.67 |

Recall vs fault size (IsolationForest): dead regions of 0.5–1.3 (η × φ area), calorimeter shifts
of 1–5 % and every noise burst are all caught. Misalignment is the hard case: 0/6 at 200–290 µm,
4/6 at 290–410 µm, 6/6 at 410–500 µm. With 2000 events per block, the muon curvature bias of
the smallest shifts is within the block-to-block noise.

Honest note: on this data the simple χ² baseline is as good as the forest, and it tolerates a
threshold safety margin much better. With `THRESHOLD_MARGIN=0.5` χ² keeps recall 0.94 at
FPR 0.000, while the forest drops to 0.66, because its scores are bounded and the margin eats
its tail. A per-block FPR of 0.6 % still sends ~11 % of good 20-block runs to manual review.
`MODEL_KIND=chi2 THRESHOLD_MARGIN=0.5` is the better operating point if that matters.

![ROC](docs/img/roc.png)

### 4. End-to-end test

`make e2e` runs 3 runs × 20 lumi blocks (1000 events, ¼ noise for speed). Run 1 has no faults;
runs 2 and 3 have a 40 % fault probability per block. The model is trained on 8 separate
reference runs. The test asserts that every block is processed and registered in its run
dataset, that run 1 is auto-signed-off with a closed dataset labelled `dq_status=good`, that
runs 2 and 3 are `pending_manual`, that recall ≥ 0.6 and FPR ≤ 0.05, and that approving closes
the remaining datasets. Last run: **recall 1.00, FPR 0.00** (18 faulty / 42 good blocks).

### 5. Load test, dashboard and resource usage

`make load` ramps the input to 1×, 3× and 10× of `RATE` with 1 and N workers. It writes
`results/load/{samples.csv,summary.json,load.png,docker_stats.txt}`: backlog and latency over
time, reconstruction CPU per block, and a `docker stats` snapshot per step.

**Not measured here.** The development machine had ~4 GB of free disk (too little for the Rucio
images), and kind and Multipass were not installed. So `make load` and the kind/VM demo were not
run, and the dashboard screenshot and the full-setup RAM figure are still to be added by running
them. What was measured: a smoke test of the local-mode compose stack (pipeline services +
Postgres, with `CATALOG_BACKEND=fake` instead of Rucio), driven by the host emulator and the bash
uploader with real Open Data blocks (2000 events, ≈ 38 MB each; 166 MB for a block with a noise burst). The trainer container
published the model, the faulty blocks (calo_scale, noise_burst) were flagged, the clean ones
were not, and the run went to `pending_manual` and was approved through the dashboard form.
Reconstruction took 0.17–0.19 s CPU per block (2.1 s for a block with a 7.7× noise burst), with
2–6 s from upload to score. Idle `docker stats`:

| container | memory |
|---|---|
| postgres | 29 MiB |
| ingest-api | 106 MiB |
| dq-worker (1) | 25 MiB idle |
| signoff | 37 MiB |
| dashboard | 135 MiB |

Memory limits set in the manifests and compose files: Postgres 256 Mi, ingest 256 Mi,
2 workers × 512 Mi, sign-off 192 Mi, dashboard 256 Mi, Rucio server 768 Mi + DB 256 Mi +
3 daemons × 256 Mi, VM 1 GiB, kind node ~1 GiB. In total that is about 5 GiB, within the
~7 GB budget.

## Testing

| Suite | Count | What |
|---|---|---|
| C++ (GoogleTest) | 72 | config/hash, helix–layer intersection, curvature ↔ pT for both charges, sagitta, shower energy conservation, energy resolution, noise, each fault on a hand-made event, pacing (fake clock + real clock), block boundaries, atomic writes, determinism, format round trip, CLI/config file |
| Python unit | 165 | formats incl. C++ ↔ Python cross-reads, Open Data conversion, fits, reconstruction, **sim ↔ reco closure** (nominal and 3× noise), **fault visibility**, features, models, thresholds, model store, state machine, Rucio adapter (FakeCatalog + stubbed client + unreachable real client), trainer, uploader, deployment consistency |
| Integration (Postgres) | 39 | queue claiming with concurrent workers (no double claims, SKIP LOCKED), idempotent ingest incl. Rucio, Rucio outage + retry, worker, sign-off controller, dashboard |
| Rucio integration | 4 | against `make rucio` (`RUCIO_URL=... pytest -m rucio`) |
| End-to-end | 4 + 1 | in-process (always) and against local mode (`make e2e-local`) |

CI (`.github/workflows/ci.yml`) runs the C++ build and tests, pytest with a Postgres service,
the in-process end-to-end test, OpenVox `parser validate`, kubeconform on the kustomize output,
`docker compose config` and shellcheck.

## Notes

- **Security:** demo only. The dashboard has no authentication (single demo user, name typed
  into the form). The Rucio passwords in `rucio/` and `deploy/k8s/secret.yaml` are documented
  dev defaults.
- **Disk:** raw data is generated on the fly and never pre-generated. On T0_DISK, disk use is
  bounded by the Rucio rule lifetime: judge-cleaner removes expired rules and the greedy reaper
  deletes the files. The VM's `sent/` directory is cleaned by a timer. The trainer's dataset pass
  deletes every block right after extracting its features.
- **Rejecting a run never deletes data:** it only labels the dataset (`dq_status=bad`) and closes it.
- **Non-goals (v1):** pattern recognition, endcaps, material effects, FTS / multi-RSE
  replication, real authentication, GPUs / deep-learning frameworks, Helm.
