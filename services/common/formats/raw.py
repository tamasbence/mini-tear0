"""Raw lumi-block files written by the emulator (FORMAT.md §2).

A decoded block keeps the hits of all events in flat numpy arrays plus an
event-index array per hit type, which is what the vectorised reconstruction wants.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass

import numpy as np

MAGIC = b"T0RAW001"
TRAILER_MAGIC = b"T0RAWEND"
VERSION = 1

HEADER = struct.Struct("<8sIIIIIIQ16s")
EVENT_HEADER = struct.Struct("<QIIII")
TRAILER = struct.Struct("<8sII")

TRACKER_DTYPE = np.dtype(
    [("layer", "u1"), ("label", "u1"), ("_reserved", "<u2"), ("x", "<f4"), ("y", "<f4"), ("z", "<f4")]
)
CALO_DTYPE = np.dtype([("ieta", "<u2"), ("iphi", "<u2"), ("energy", "<f4")])
MUON_DTYPE = np.dtype(
    [("station", "u1"), ("label", "u1"), ("_reserved", "<u2"), ("x", "<f4"), ("y", "<f4"), ("z", "<f4")]
)
assert HEADER.size == 56 and EVENT_HEADER.size == 24 and TRAILER.size == 16
assert TRACKER_DTYPE.itemsize == 16 and CALO_DTYPE.itemsize == 8 and MUON_DTYPE.itemsize == 16


class RawFormatError(ValueError):
    """The bytes are not a valid raw lumi block."""


@dataclass(frozen=True)
class BlockHeader:
    run: int
    lb: int
    n_events: int
    lbs_in_run: int
    detector_hash: int
    emulator_version: str


@dataclass
class RawEvent:
    """One event's hits, used when writing blocks from Python (tests, tools)."""

    event_number: int
    tracker: np.ndarray
    calo: np.ndarray
    muon: np.ndarray

    @classmethod
    def empty(cls, event_number: int = 0) -> RawEvent:
        return cls(event_number, np.zeros(0, TRACKER_DTYPE), np.zeros(0, CALO_DTYPE), np.zeros(0, MUON_DTYPE))


@dataclass
class RawBlock:
    header: BlockHeader
    event_numbers: np.ndarray
    tracker: np.ndarray
    tracker_event: np.ndarray
    calo: np.ndarray
    calo_event: np.ndarray
    muon: np.ndarray
    muon_event: np.ndarray

    @property
    def n_events(self) -> int:
        return self.header.n_events


def parse_header(data: bytes) -> BlockHeader:
    if len(data) < HEADER.size:
        raise RawFormatError("raw block: shorter than the header")
    magic, version, run, lb, n_events, lbs_in_run, _, det_hash, emu = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise RawFormatError("raw block: bad magic")
    if version != VERSION:
        raise RawFormatError(f"raw block: unsupported format version {version}")
    if lb < 1 or lbs_in_run < 1 or lb > lbs_in_run:
        raise RawFormatError(f"raw block: invalid lumi block {lb}/{lbs_in_run}")
    return BlockHeader(run, lb, n_events, lbs_in_run, det_hash, emu.rstrip(b"\0").decode("ascii"))


def check_trailer(data: bytes, header: BlockHeader) -> None:
    if len(data) < HEADER.size + TRAILER.size:
        raise RawFormatError("raw block: truncated (no trailer)")
    magic, n_events, _ = TRAILER.unpack_from(data, len(data) - TRAILER.size)
    if magic != TRAILER_MAGIC:
        raise RawFormatError("raw block: truncated (bad trailer)")
    if n_events != header.n_events:
        raise RawFormatError("raw block: trailer event count mismatch")


def validate_file(path: str | os.PathLike) -> BlockHeader:
    """Cheap validation (header + trailer) without decoding the hits."""
    with open(path, "rb") as f:
        head = f.read(HEADER.size)
        header = parse_header(head)
        size = f.seek(0, os.SEEK_END)
        if size < HEADER.size + TRAILER.size:
            raise RawFormatError("raw block: truncated (no trailer)")
        f.seek(size - TRAILER.size)
        check_trailer(head + f.read(TRAILER.size), header)
    return header


def decode_block(data: bytes) -> RawBlock:
    header = parse_header(data)
    check_trailer(data, header)
    n = header.n_events
    event_numbers = np.empty(n, dtype=np.uint64)
    counts = np.empty((n, 3), dtype=np.int64)
    tracker, calo, muon = [], [], []
    pos = HEADER.size
    end = len(data) - TRAILER.size
    try:
        for i in range(n):
            event_numbers[i], n_trk, n_calo, n_muon, _ = EVENT_HEADER.unpack_from(data, pos)
            pos += EVENT_HEADER.size
            counts[i] = (n_trk, n_calo, n_muon)
            for out, dtype, count in ((tracker, TRACKER_DTYPE, n_trk), (calo, CALO_DTYPE, n_calo),
                                      (muon, MUON_DTYPE, n_muon)):
                out.append(np.frombuffer(data, dtype=dtype, count=count, offset=pos))
                pos += count * dtype.itemsize
    except (struct.error, ValueError) as exc:
        raise RawFormatError(f"raw block: truncated event data ({exc})") from exc
    if pos != end:
        raise RawFormatError("raw block: event data does not match the trailer position")

    def concat(parts, dtype):
        return np.concatenate(parts) if parts else np.zeros(0, dtype)

    events = np.arange(n)
    return RawBlock(
        header=header,
        event_numbers=event_numbers,
        tracker=concat(tracker, TRACKER_DTYPE),
        tracker_event=np.repeat(events, counts[:, 0]),
        calo=concat(calo, CALO_DTYPE),
        calo_event=np.repeat(events, counts[:, 1]),
        muon=concat(muon, MUON_DTYPE),
        muon_event=np.repeat(events, counts[:, 2]),
    )


def read_block(path: str | os.PathLike) -> RawBlock:
    with open(path, "rb") as f:
        return decode_block(f.read())


def encode_block(header: BlockHeader, events: list[RawEvent]) -> bytes:
    if header.n_events != len(events):
        raise ValueError("header.n_events does not match the number of events")
    parts = [HEADER.pack(MAGIC, VERSION, header.run, header.lb, header.n_events, header.lbs_in_run, 0,
                         header.detector_hash, header.emulator_version.encode("ascii")[:16])]
    for ev in events:
        parts.append(EVENT_HEADER.pack(ev.event_number, len(ev.tracker), len(ev.calo), len(ev.muon), 0))
        parts.append(np.ascontiguousarray(ev.tracker, TRACKER_DTYPE).tobytes())
        parts.append(np.ascontiguousarray(ev.calo, CALO_DTYPE).tobytes())
        parts.append(np.ascontiguousarray(ev.muon, MUON_DTYPE).tobytes())
    parts.append(TRAILER.pack(TRAILER_MAGIC, header.n_events, 0))
    return b"".join(parts)


def block_file_name(run: int, lb: int) -> str:
    return f"run{run:06d}_lb{lb:04d}.raw"
