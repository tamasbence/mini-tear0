import importlib.util
import sys

from services.common.detector import REPO_ROOT

# scripts/ is not a package: load the script as a module (registered, as dataclasses require).
spec = importlib.util.spec_from_file_location("load_test", REPO_ROOT / "scripts" / "load_test.py")
load_test = importlib.util.module_from_spec(spec)
sys.modules["load_test"] = load_test
spec.loader.exec_module(load_test)
Sample = load_test.Sample


def samples(workers, mult, backlogs, phases):
    return [Sample(workers, mult, phase, float(i * 2), b, 1.0, 0.5, 3.0 + b, 0.1)
            for i, (b, phase) in enumerate(zip(backlogs, phases, strict=True))]


def test_summary_per_step():
    data = (samples(1, 10.0, [0, 4, 9, 6, 2, 0], ["load"] * 3 + ["drain"] * 3)
            + samples(3, 10.0, [0, 1, 1, 0], ["load"] * 3 + ["drain"]))
    one, three = load_test.summarize(data)
    assert (one["workers"], one["peak_backlog"], one["drain_s"], one["keeps_up"]) == (1, 9, 6.0, True)
    assert three["peak_backlog"] == 1 and three["mean_reco_s"] == 0.1
    assert one["mean_latency_s"] > three["mean_latency_s"]


def test_unfinished_drain_is_reported():
    (row,) = load_test.summarize(samples(1, 3.0, [5, 8, 12], ["load", "load", "drain"]))
    assert not row["keeps_up"]


def test_plot(tmp_path):
    load_test.plot(samples(1, 1.0, [0, 1, 0], ["load"] * 3), tmp_path / "load.png")
    assert (tmp_path / "load.png").stat().st_size > 1000
