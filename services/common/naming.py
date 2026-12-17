"""Rucio names and deterministic storage paths."""

from __future__ import annotations

import hashlib

DEFAULT_SCOPE = "data26_demo"


def dataset_name(run: int) -> str:
    return f"run{run:06d}.raw"


def file_name(run: int, lb: int) -> str:
    return f"run{run:06d}_lb{lb:04d}.raw"


def deterministic_path(scope: str, name: str) -> str:
    """Relative path of a file on a deterministic RSE.

    Mirrors Rucio's default `hash` lfn2pfn algorithm, so the ingest API can place the
    file exactly where Rucio expects it and register it in place:
    `<scope>/<md5(scope:name)[0:2]>/<md5[2:4]>/<name>` (user/group scopes use '/' for '.').
    """
    md5 = hashlib.md5(f"{scope}:{name}".encode()).hexdigest()
    scope_path = scope.replace(".", "/") if scope.startswith(("user.", "group.")) else scope
    return f"{scope_path}/{md5[0:2]}/{md5[2:4]}/{name}"
