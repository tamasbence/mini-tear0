# Binary formats (the C++ ↔ Python contract)

All integers and floats are **little-endian**. Floats are IEEE-754 `f32`. "reserved" bytes are written as
zero and ignored on read. Units: GeV, metres, radians.

Reference implementations:
C++ `daq_emulator/src/truth_pool.cpp`, `daq_emulator/src/raw_format.cpp`;
Python `services/common/formats/truth_pool.py`, `services/common/formats/raw.py`.

## 1. Truth pool — `data/pool/events.npy`

The pool holds the Open Data reconstructed leptons that the toy detector treats as the "truth".

The file is a standard [NumPy `.npy`](https://numpy.org/doc/stable/reference/generated/numpy.lib.format.html)
file, version 1.0, holding a 1-D structured array: `np.load("data/pool/events.npy")` reads it. The text
header describes the record layout and the number of events. The C++ reader accepts only the layout
below, written the way NumPy writes it.

After the header come `n_events` fixed-size records (100 bytes each; field names are those of
`RECORD_DTYPE` in `truth_pool.py`):

| offset | type      | field                                  |
|-------:|-----------|----------------------------------------|
| 0      | u64       | event number                           |
| 8      | u32       | run number                             |
| 12     | u8        | number of leptons (2–4)                |
| 13     | u8[3]     | reserved                               |
| 16     | f32       | missing transverse energy              |
| 20     | lepton[4] | 4 × 20-byte lepton slots               |

Lepton slot (20 bytes), unused slots are all zero:

| offset | type | field                               |
|-------:|------|-------------------------------------|
| 0      | f32  | pT                                  |
| 4      | f32  | η                                   |
| 8      | f32  | φ                                   |
| 12     | f32  | E                                   |
| 16     | i8   | type: 11 electron, 13 muon          |
| 17     | i8   | charge: ±1                          |
| 18     | u8[2]| reserved                            |

`data/pool/events.parquet` carries the same content (one row per event, lepton fields as lists) for
Python tests and reference plots.

## 2. Raw lumi-block file — `run<RRRRRR>_lb<LLLL>.raw`

One file per luminosity block, written atomically by the emulator (`.raw.tmp` → fsync → rename).

Block header (56 bytes):

| offset | type     | field                                               |
|-------:|----------|-----------------------------------------------------|
| 0      | char[8]  | magic `T0RAW001`                                    |
| 8      | u32      | format version (`1`)                                |
| 12     | u32      | run number                                          |
| 16     | u32      | lumi block number (1-based)                         |
| 20     | u32      | number of events in this block                      |
| 24     | u32      | number of lumi blocks in this run (run completeness)|
| 28     | u32      | reserved                                            |
| 32     | u64      | detector config hash (FNV-1a 64 of `detector.yaml`) |
| 40     | char[16] | emulator version, NUL-padded ASCII                  |

Then `n_events` events. Event header (24 bytes):

| offset | type | field                    |
|-------:|------|--------------------------|
| 0      | u64  | event number             |
| 8      | u32  | number of tracker hits   |
| 12     | u32  | number of calo cells     |
| 16     | u32  | number of muon hits      |
| 20     | u32  | reserved                 |

followed by the hit arrays, in this order:

Tracker hit (16 bytes): `u8 layer, u8 label, u16 reserved, f32 x, f32 y, f32 z`

Calorimeter cell (8 bytes): `u16 ieta, u16 iphi, f32 energy`
— each `(ieta, iphi)` appears at most once per event (signal and noise are summed).

Muon hit (16 bytes): `u8 station, u8 label, u16 reserved, f32 x, f32 y, f32 z`

Block trailer (16 bytes): `char[8] magic "T0RAWEND", u32 n_events (repeat), u32 reserved`.
A missing or inconsistent trailer means a truncated file and is rejected by the ingest API.

### Hidden particle label

`label` is the 1-based index of the truth lepton that produced the hit and `0` for noise. The
reconstruction groups hits by this label, deliberately skipping pattern recognition. A real
detector has no such label.

### Calorimeter indexing

`deta = 2·calo_eta_max / calo_n_eta`, `dphi = 2π / calo_n_phi`;
`ieta = floor((η + calo_eta_max) / deta)`, `iphi = floor(φ' / dphi)` with `φ' = φ mod 2π ∈ [0, 2π)`.
The cell centre is `η = −calo_eta_max + (ieta + ½)·deta`, `φ = (iphi + ½)·dphi`.

## 3. Truth side-files (written by the emulator, never read by the pipeline)

`truth_faults.jsonl` — one line per block (appended), including fault-free blocks:

```json
{"run": 1, "lb": 3, "fault": "calo_scale", "params": {"delta": 0.031}}
{"run": 1, "lb": 4, "fault": "none", "params": {}}
```

Fault names: `none`, `dead_region` (`eta_min, eta_max, phi_min, phi_width`), `calo_scale` (`delta`),
`noise_burst` (`fraction, multiplier`), `misalignment` (`layer, shift_m`).

`truth_events.jsonl` — optional, every N-th event (`--truth-sample-every N`):

```json
{"run": 1, "lb": 1, "index": 0, "event_number": 123,
 "leptons": [{"label": 1, "pt": 41.2, "eta": 0.3, "phi": 1.2, "e": 43.1, "type": 11, "charge": -1}]}
```

`index` is the event's position inside its block, so truth and reconstruction can be matched by
`(run, lb, index, label)`.
