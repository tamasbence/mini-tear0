"""Truth pool `events.bin`: fixed 100-byte records of up to 4 leptons (FORMAT.md §1)."""

from __future__ import annotations

import os
import struct

import numpy as np

MAGIC = b"T0POOL01"
VERSION = 1
MAX_LEPTONS = 4
ELECTRON, MUON = 11, 13
HEADER = struct.Struct("<8sIIQ")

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
    return HEADER.pack(MAGIC, VERSION, RECORD_DTYPE.itemsize, len(records)) + records.tobytes()


def decode_pool(data: bytes) -> np.ndarray:
    if len(data) < HEADER.size:
        raise ValueError("truth pool: file too short")
    magic, version, record_size, n = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise ValueError("truth pool: bad magic")
    if version != VERSION or record_size != RECORD_DTYPE.itemsize:
        raise ValueError("truth pool: unsupported version or record size")
    if len(data) - HEADER.size != n * record_size:
        raise ValueError("truth pool: size mismatch")
    return np.frombuffer(data, dtype=RECORD_DTYPE, count=n, offset=HEADER.size).copy()


def write_pool(path: str | os.PathLike, records: np.ndarray) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(encode_pool(records))
    os.replace(tmp, path)


def read_pool(path: str | os.PathLike) -> np.ndarray:
    with open(path, "rb") as f:
        return decode_pool(f.read())
