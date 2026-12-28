"""Truth pool `events.npy`: NumPy array of 100-byte records, up to 4 leptons (FORMAT.md §1).

`np.load` reads the file too; the functions here also check the record layout.
"""

from __future__ import annotations

import io
import os

import numpy as np

MAX_LEPTONS = 4
ELECTRON, MUON = 11, 13

LEPTON_DTYPE = np.dtype(
    [("pt", "<f4"), ("eta", "<f4"), ("phi", "<f4"), ("e", "<f4"),
     ("type", "i1"), ("charge", "i1"), ("_reserved", "V2")]
)
RECORD_DTYPE = np.dtype(
    [("event_number", "<u8"), ("run_number", "<u4"), ("n_lep", "u1"), ("_reserved", "V3"),
     ("met", "<f4"), ("leptons", LEPTON_DTYPE, (MAX_LEPTONS,))]
)
assert LEPTON_DTYPE.itemsize == 20 and RECORD_DTYPE.itemsize == 100


def empty_records(n: int) -> np.ndarray:
    return np.zeros(n, dtype=RECORD_DTYPE)


def encode_pool(records: np.ndarray) -> bytes:
    records = np.ascontiguousarray(records, dtype=RECORD_DTYPE)
    if np.any(records["n_lep"] > MAX_LEPTONS):
        raise ValueError("more than 4 leptons in an event")
    buf = io.BytesIO()
    np.lib.format.write_array(buf, records, version=(1, 0), allow_pickle=False)
    return buf.getvalue()


def decode_pool(data: bytes) -> np.ndarray:
    buf = io.BytesIO(data)
    records = np.lib.format.read_array(buf, allow_pickle=False)  # ValueError if malformed
    if records.dtype != RECORD_DTYPE or records.ndim != 1:
        raise ValueError("truth pool: unexpected record layout")
    if buf.read(1):
        raise ValueError("truth pool: size mismatch")
    return records


def write_pool(path: str | os.PathLike, records: np.ndarray) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(encode_pool(records))
    os.replace(tmp, path)


def read_pool(path: str | os.PathLike) -> np.ndarray:
    with open(path, "rb") as f:
        return decode_pool(f.read())
