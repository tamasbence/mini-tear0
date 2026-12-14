# Mini Tier-0: toy reconstruction, Rucio and automated data-quality sign-off

A small, laptop-sized imitation of a slice of the ATLAS Tier-0 chain: a C++ toy detector + DAQ
emulator streams lumi-block files, a Python pipeline on Kubernetes reconstructs leptons from
the hits, scores every block with an anomaly-detection model and signs runs off automatically
(or asks a human), while every file is catalogued in Rucio.

Status: design. See [SPEC.md](SPEC.md) for the full specification.

## What is real and what is simulated

- **Real:** the input events. ATLAS Open Data supplies *reconstructed* leptons
  (pT, η, φ, E, flavour, charge).
- **Simulated:** everything after that. The Open Data leptons are used as the **"truth"** fed
  into a **toy detector** (solenoid, barrel tracker, η–φ calorimeter grid, muon stations).
  The toy detector's **hits stand in for raw data**.
- **Simplified:** the pipeline's **reconstruction is a stand-in for ATLAS reconstruction**.
- **Faults** are injected at hit level in the emulator; the record of which fault was injected
  is only used to evaluate the pipeline, never by the pipeline itself.

## Architecture

```
[host, offline]  make data ──► data/pool/events.bin + events.parquet  (Open Data leptons = "truth")
                         │ (mounted into the VM)
                         ▼
[VM, OpenVox-provisioned]
   daq-emulator (C++): sample event → toy detector sim → fault → lumi-block raw file
        ──► /var/daq/outbox/*.raw ──► uploader (systemd) ──HTTP──►
                                                                   │
[kind cluster]                                                     ▼
   ingest-api (FastAPI) ──► T0_DISK storage dir + Postgres (lumi_blocks table = work queue)
        └──► Rucio: register replica, attach to run dataset, add buffer rule
   dq-worker ×N ──► reconstruction (hits → leptons) → features → model score → flag
   signoff-controller ──► per-run decision (auto / pending manual / timeout) ──► Rucio: close dataset
   trainer (Job) ──► versioned model artifact on a PVC
   dashboard (FastAPI + plain HTML) ──► runs, blocks, scores, histograms, Rucio state, approve/reject

[docker compose next to kind, on the "kind" docker network]
   rucio-server + rucio-db + judge-evaluator + judge-cleaner + reaper
   T0_DISK RSE = host directory mounted into the kind node and the Rucio containers
```

**Local mode** (no VM, no kind) runs the same services with `docker compose` and the emulator
on the host, for development, CI and the end-to-end test.

## Plan

1. Data fetch + truth pool format.
2. Toy detector model + C++ emulator (simulation, faults, pacing).
3. Python reconstruction; features, trainer and evaluation offline on emulator output.
4. Minimal Rucio + catalog adapter.
5. Services + Postgres + Rucio in local mode, integration and end-to-end tests.
6. kind deployment.
7. VM + OpenVox provisioning + uploader.
8. Dashboard polish, load test, README results.

## Constraints

- Whole demo (VM + kind + services + Rucio) within ~7 GB RAM and 2–4 cores.
- No ROOT in C++; Python reads ROOT files with `uproot`.
- Raw data generated on the fly, never pre-generated; disk bounded by the Rucio buffer lifetime.
- Reproducible from a fresh clone with `make`, deterministic for a fixed seed.
