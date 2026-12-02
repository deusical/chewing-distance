"""Arrival bin boundaries, split-release consistency and optional validation."""

import json
import math

import pytest

from chewing_distance.arrivals import FILENAME, build_arrivals, count_arrivals, write_arrivals
from chewing_distance.cli import main
from chewing_distance.validate import validate_data_dir
from test_type_metrics import _build_berkeley


def test_arrival_boundaries_primary_type_and_restrictions():
    poi = {"t": 301, "t2": 220}
    timed = [
        (poi, 0, 0.5),
        (poi, 0.50001, 10),
        (poi, 10, 12.5),
        (poi, 12.5, 15),
        (poi, 25, 25.00001),
        (poi, math.inf, 25),
        ({"t": 220, "rest": True}, 0, 0),
        ({"t": 113}, 25.1, math.inf),
    ]
    assert count_arrivals(timed) == {
        "301": [
            [[0, 1], [2, 1], [20, 1], [25, 1], [50, 1]],
            [[1, 1], [20, 1], [25, 1], [30, 1], [50, 1]],
        ],
    }


def test_release_sidecar_is_deterministic_and_additive(tmp_path):
    root = _build_berkeley(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    assert main(["build-arrivals", "--data-dir", str(root)]) == 0
    path = root / FILENAME
    data = path.read_bytes()
    payload = json.loads(data)
    assert payload["schema_version"] == "1.0"
    assert payload["bin_seconds"] == 30
    assert payload["max_seconds"] == 1500
    site = payload["sites"]["uc_berkeley"]
    row = json.loads((root / "index.json").read_bytes())["sites"][0]
    assert site["graph_hash"] == row["graph_hash"]
    assert site["poi_hashes"] == row["poi_hashes"]
    assert site["types"]
    assert validate_data_dir(root).ok
    write_arrivals(root, site_ids=["uc_berkeley"])
    assert path.read_bytes() == data
    assert all(p.read_bytes() == old for p, old in before.items())
    assert build_arrivals(root, site_ids=[])["sites"] == {}
    with pytest.raises(ValueError, match="Unknown site"):
        build_arrivals(root, site_ids=["not_a_site"])


def test_validator_detects_corruption_and_stale_inputs(tmp_path):
    root = _build_berkeley(tmp_path)
    path = write_arrivals(root)
    payload = json.loads(path.read_bytes())
    site = payload["sites"]["uc_berkeley"]
    code = next(iter(site["types"]))
    hist = next(h for h in site["types"][code] if h)
    hist[0][1] += 1
    path.write_text(json.dumps(payload), encoding="utf-8")
    report = validate_data_dir(root)
    assert not report.ok
    assert any("whole-minute curve differs" in e for e in report.errors)
    site["graph_hash"] = "stale"
    hist[0][0] = 51
    path.write_text(json.dumps(payload), encoding="utf-8")
    report = validate_data_dir(root)
    assert any("hashes differ" in e for e in report.errors)
    assert any("invalid sparse histogram" in e for e in report.errors)
    graph = root / "sites" / "uc_berkeley" / "graph.json"
    graph.write_bytes(graph.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash differs"):
        write_arrivals(root)


def test_split_rebuild_refreshes_enabled_arrival_metrics(tmp_path):
    root = _build_berkeley(tmp_path)
    path = write_arrivals(root, site_ids=[])
    assert json.loads(path.read_bytes())["sites"] == {}
    _build_berkeley(tmp_path)
    assert set(json.loads(path.read_bytes())["sites"]) == {"uc_berkeley"}
    assert validate_data_dir(root).ok
