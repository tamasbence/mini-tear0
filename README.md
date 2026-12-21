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

## Architecture

```
[host, offline]  make data ──► data/pool/events.bin + events.parquet  (Open Data leptons = "truth")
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
make venv emulator          # Python env (+ cmake), build the C++ emulator, run its unit tests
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

### Reconstruction (in `services/common/reco`, vectorised over a whole lumi block)

Tracker hits are grouped by (event, label). An origin-constrained algebraic (Kåsa) circle fit
gives R → pT = 0.3·B·R, φ₀ from the tangent at the origin and the charge from the bending
direction. A straight-line fit of z against r gives η. Electrons are tracks whose 3×3 calorimeter
window around the extrapolated impact point holds at least half the track momentum (E = cluster
sum). Muons are tracks with hits in at least 2 muon stations (E from pT and η). Reconstruction
is fast enough in numpy (well under a second per 2000-event block).

### Features and models

Per lumi block, normalised per event: electron and muon η–φ occupancy (10 × 16), electron and
muon pT spectra (log bins), dilepton mass 70–110 GeV (best same-flavour opposite-charge pair),
lepton multiplicity, Z→ee and Z→μμ peak position and width (iterated windowed mean), muon
⟨q/pT⟩ (a sagitta-bias monitor), hits per track, noise hits per event, calorimeter cells per
event and noise level.

- **χ² baseline:** χ²/ndf of every histogram and scalar against the reference mean; score = worst one.
- **IsolationForest (default):** run on the order statistics of those per-histogram deviations
  (largest, 2nd, 3rd, mean) rather than the raw ~360 bins: random splits rarely pick the few
  bins that matter, and features that are constant in good blocks can never be split on.
- **Autoencoder:** `MLPRegressor` (32-8-32), score = reconstruction error.
- **Threshold:** the (1 − target FPR) quantile of held-out good runs, optionally plus a
  safety margin of `THRESHOLD_MARGIN` × (quantile − median). The margin defaults to 0.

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
