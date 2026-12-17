"""Download ATLAS Open Data (13 TeV 2025 education release, 2to4lep skim) and convert it
into the truth pool: data/pool/events.bin (+ events.parquet).

    python -m data_fetch.fetch --max-mb 300           # real Open Data (default)
    python -m data_fetch.fetch --synthetic 200000     # no download: synthetic Z events

Whole files are downloaded (resumable, with a size cap) and then read locally with
uproot, keeping only the lepton branches.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import numpy as np

from services.common.formats.truth_pool import write_pool

log = logging.getLogger("data_fetch")

RELEASE = "2025e-13tev-beta"
SKIM = "2to4lep"
# Used when atlasopenmagic is unavailable (same files, CERN Open Data portal).
FALLBACK_URLS = [
    f"https://opendata.cern.ch/eos/opendata/atlas/rucio/opendata/ODEO_FEB2025_v0_2to4lep_data15_period{p}.2to4lep.root"
    for p in "DEFGHJ"
]
TREE = "analysis"


def locate_urls() -> list[str]:
    try:
        import warnings

        import atlasopenmagic as atom
        atom.set_release(RELEASE)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # get_urls_data is the skim-level call
            urls = atom.get_urls_data(SKIM, protocol="https")
        urls = [u.removeprefix("simplecache::") for u in urls]
        if urls:
            return sorted(urls)
    except Exception as exc:  # noqa: BLE001 - any failure: use the portal URLs
        log.warning("atlasopenmagic unavailable (%s); using fallback URLs", exc)
    return FALLBACK_URLS


def remote_size(url: str) -> int | None:
    import requests
    resp = requests.head(url, allow_redirects=True, timeout=30)
    resp.raise_for_status()
    return int(resp.headers["content-length"]) if "content-length" in resp.headers else None


def download(url: str, dest: Path) -> Path:
    """Resumable download to dest (a .part file is renamed when complete)."""
    import requests
    if dest.exists():
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    offset = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with requests.get(url, headers=headers, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        mode = "ab" if offset and resp.status_code == 206 else "wb"
        with open(part, mode) as f:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                f.write(chunk)
    part.rename(dest)
    return dest


def select_files(urls: list[str], max_mb: float, sizes: dict[str, int | None]) -> list[str]:
    """First files whose cumulative size fits under max_mb (at least one file)."""
    chosen, total = [], 0
    for url in urls:
        size = sizes.get(url) or 0
        if chosen and total + size > max_mb * 1e6:
            break
        chosen.append(url)
        total += size
    return chosen


def convert_files(paths: list[Path]) -> np.ndarray:
    import uproot

    from .convert import LEPTON_BRANCHES, OPTIONAL_BRANCHES, to_records
    chunks = []
    for path in paths:
        with uproot.open(path) as f:
            tree = f[TREE]
            branches = list(LEPTON_BRANCHES) + [b for b in OPTIONAL_BRANCHES if b in tree]
            for arrays in tree.iterate(branches, step_size="100 MB"):
                chunks.append(to_records(arrays))
                log.info("%s: %d events so far", path.name, sum(len(c) for c in chunks))
    return np.concatenate(chunks)


def write_parquet(records: np.ndarray, path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    lep = records["leptons"]
    n_lep = records["n_lep"].astype(int)
    columns = {"event_number": records["event_number"], "run_number": records["run_number"], "met": records["met"]}
    for name in ("pt", "eta", "phi", "e", "type", "charge"):
        columns[f"lep_{name}"] = pa.array([row[:k].tolist() for row, k in zip(lep[name], n_lep, strict=True)])
    pq.write_table(pa.table(columns), path)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=Path("data/pool"))
    p.add_argument("--cache", type=Path, default=Path("data/raw"), help="downloaded ROOT files")
    p.add_argument("--max-mb", type=float, default=300, help="download size cap (up to ~2000)")
    p.add_argument("--max-files", type=int, default=0, help="0 = as many as fit under --max-mb")
    p.add_argument("--synthetic", type=int, default=0, help="generate N synthetic events instead")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if a.synthetic:
        from .synthetic import generate_events
        records = generate_events(a.synthetic, seed=a.seed)
    else:
        urls = locate_urls()
        sizes = {u: remote_size(u) for u in urls[: max(a.max_files, 0) or len(urls)]}
        chosen = select_files(list(sizes), a.max_mb, sizes)
        a.cache.mkdir(parents=True, exist_ok=True)
        paths = []
        for url in chosen:
            dest = a.cache / url.rsplit("/", 1)[-1]
            action = "using cached" if dest.exists() else "downloading"
            log.info("%s %s (%.0f MB)", action, url, (sizes[url] or 0) / 1e6)
            paths.append(download(url, dest))
        records = convert_files(paths)

    a.out.mkdir(parents=True, exist_ok=True)
    write_pool(a.out / "events.bin", records)
    write_parquet(records, a.out / "events.parquet")
    n_e = int(np.sum(records["leptons"]["type"] == 11))
    n_mu = int(np.sum(records["leptons"]["type"] == 13))
    log.info("wrote %d events (%d electrons, %d muons) to %s", len(records), n_e, n_mu, a.out)


if __name__ == "__main__":
    main()
