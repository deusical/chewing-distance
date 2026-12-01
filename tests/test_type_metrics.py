"""Primary-type counting for `metrics_types.json` / `metrics_groups.json` (schema 3.1) and its invariants."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from chewing_distance.merge_all import (
    _count_types_primary,
    _sum_types_into_groups,
    build_v3_split_release,
)
from chewing_distance.taxonomy import load_taxonomy_manifest, parse_lens_query
from chewing_distance.validate import validate_data_dir, validate_site_metrics

from test_v3_split_bundles import _make_campus_graph_bundle, _sample_berkeley_domain_pois


def _group_lenses() -> list[tuple[str, frozenset[int]]]:
    tax = load_taxonomy_manifest()
    return [(g["path"], parse_lens_query(g["path"])) for d in tax["domains"] for g in d["groups"]]


def _group_codes() -> dict[str, list[int]]:
    return {gp: sorted(codes) for gp, codes in _group_lenses()}


def _poi(t: int, t2: int | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"t": t}
    if t2 is not None:
        p["t2"] = t2
    return p


def test_count_types_primary_counts_each_poi_once_under_primary_t() -> None:
    # CVS-style: pharmacy (301) with secondary convenience (220) -> counted ONLY under 301.
    timed = [
        (_poi(301, 220), 4.0, 6.0),  # border<=10, point<=10
        (_poi(220), 11.0, 20.0),  # border in (10, 12.5]
        (_poi(220), 14.0, 20.0),  # border in (12.5, 15]
    ]
    counts = _count_types_primary(timed)
    assert counts == {"220": [0, 0, 2, 1], "301": [1, 1, 1, 1]}


def test_count_types_primary_horizons_and_eligibility() -> None:
    timed = [
        (_poi(113), 10.0, 10.0),  # exactly on the 10-minute boundary counts for both
        (_poi(113), 12.5, 30.0),  # lunch boundary is inclusive (<= 12.5)
        (_poi(113), 15.0, 30.0),  # 15-minute boundary is inclusive
        (_poi(113), 15.01, 30.0),  # ineligible: > 15 border and > 10 point
        (_poi(113), 16.0, 9.0),  # reachable from the point preset only
    ]
    assert _count_types_primary(timed) == {"113": [1, 2, 3, 2]}


def test_count_types_primary_is_sparse_and_sorted() -> None:
    timed = [
        (_poi(401), 3.0, 3.0),
        (_poi(113), 3.0, 3.0),
        (_poi(150), 40.0, 40.0),  # unreachable -> all-zero -> omitted
    ]
    counts = _count_types_primary(timed)
    assert list(counts) == ["113", "401"]
    assert "150" not in counts
    assert _count_types_primary([]) == {}


def test_sum_types_into_groups_is_exact_and_dense() -> None:
    types = {"113": [2, 1, 3, 2], "141": [1, 1, 1, 1], "220": [1, 0, 1, 1], "301": [1, 1, 1, 1]}
    groups = _sum_types_into_groups(types, _group_lenses())
    assert list(groups) == [gp for gp, _ in _group_lenses()]  # dense: all 17 groups, taxonomy order
    assert groups["food.meals"] == [2, 1, 3, 2]
    assert groups["food.coffee"] == [1, 1, 1, 1]
    assert groups["grocery.convenience"] == [1, 0, 1, 1]
    assert groups["health.pharmacy"] == [1, 1, 1, 1]
    assert groups["transit.rail"] == [0, 0, 0, 0]
    for i in range(4):
        assert sum(g[i] for g in groups.values()) == sum(c[i] for c in types.values())


def _build_berkeley(tmp_path: Path) -> Path:
    out_dir = tmp_path / "data_out"
    build_v3_split_release(
        data_dir=out_dir,
        site_bundles={"uc_berkeley": _make_campus_graph_bundle("uc_berkeley", name="UC Berkeley", short_name="UC Berkeley")},
        domain_pois_by_site={"uc_berkeley": _sample_berkeley_domain_pois()},
    )
    return out_dir


def test_release_sum_invariants_types_groups_domains(tmp_path: Path) -> None:
    out_dir = _build_berkeley(tmp_path)
    assert validate_data_dir(out_dir).ok is True

    index = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
    row = index["sites"][0]
    groups = json.loads((out_dir / "metrics_groups.json").read_text(encoding="utf-8"))["groups"]["uc_berkeley"]
    types = json.loads((out_dir / "metrics_types.json").read_text(encoding="utf-8"))["types"]["uc_berkeley"]

    for gp, codes in _group_codes().items():
        for i in range(4):
            assert groups[gp][i] == sum(types.get(str(c), [0, 0, 0, 0])[i] for c in codes)

    for dom in row["domain_10m"]:
        dom_groups = [v for gp, v in groups.items() if gp.split(".")[0] == dom]
        cb = row["domain_curves_border"].get(dom)
        cp = row["domain_curves_point"].get(dom)
        assert sum(g[0] for g in dom_groups) == row["domain_10m"][dom][0] == (cb[10] if cb else 0)
        assert sum(g[1] for g in dom_groups) == row["domain_10m"][dom][1] == (cp[10] if cp else 0)
        assert sum(g[2] for g in dom_groups) == (cb[15] if cb else 0)


def test_validator_catches_broken_metrics_sums(tmp_path: Path) -> None:
    out_dir = _build_berkeley(tmp_path)
    mt_path = out_dir / "metrics_types.json"
    mg_path = out_dir / "metrics_groups.json"
    orig_mt, orig_mg = mt_path.read_bytes(), mg_path.read_bytes()

    def _write(path: Path, obj: dict[str, Any]) -> None:
        path.write_bytes((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

    # 1. A type count that no longer adds up to its group (and its domain).
    mt = json.loads(orig_mt)
    mt["types"]["uc_berkeley"]["113"][0] += 1
    mt["types"]["uc_berkeley"]["113"][2] += 1
    _write(mt_path, mt)
    rep = validate_data_dir(out_dir)
    assert rep.ok is False
    assert any("metrics_groups.json['food.meals']" in e and "sum of its types" in e for e in rep.errors)
    mt_path.write_bytes(orig_mt)

    # 2. A group inflated (e.g. old secondary-type double counting) breaks the domain sum + group sum.
    mg = json.loads(orig_mg)
    mg["groups"]["uc_berkeley"]["grocery.convenience"] = [2, 1, 2, 2]
    _write(mg_path, mg)
    rep = validate_data_dir(out_dir)
    assert rep.ok is False
    assert any("grocery.convenience" in e and "sum of its types" in e for e in rep.errors)
    assert any("grocery sum of groups border_10m" in e for e in rep.errors)
    mg_path.write_bytes(orig_mg)

    # 3. Unknown code, all-zero (non-sparse) entry, non-monotonic cell, unsorted keys.
    mt = json.loads(orig_mt)
    mt["types"]["uc_berkeley"]["999"] = [1, 1, 1, 1]
    mt["types"]["uc_berkeley"]["101"] = [1, 1, 1, 1]  # valid code, but appended out of order
    mt["types"]["uc_berkeley"]["150"] = [0, 0, 0, 0]
    mt["types"]["uc_berkeley"]["141"] = [1, 1, 1, 5]
    _write(mt_path, mt)
    errs = validate_data_dir(out_dir).errors
    assert any("unknown taxonomy type code '999'" in e for e in errs)
    assert any("all-zero" in e for e in errs)
    assert any("non-monotonic" in e and "'141'" in e for e in errs)
    assert any("not sorted" in e for e in errs)
    mt_path.write_bytes(orig_mt)

    # 4. Wrong schema / counting markers and a missing file.
    mt = json.loads(orig_mt)
    mt["counting"] = "any_type"
    mt["schema_version"] = "3.0"
    _write(mt_path, mt)
    errs = validate_data_dir(out_dir).errors
    assert any("metrics_types.json schema_version expected '3.1'" in e for e in errs)
    assert any("metrics_types.json counting expected 'primary_type'" in e for e in errs)
    mt_path.unlink()
    assert any("Missing metrics_types.json" in e for e in validate_data_dir(out_dir).errors)

    mt_path.write_bytes(orig_mt)
    assert validate_data_dir(out_dir).ok is True


def test_validate_site_metrics_unit() -> None:
    codes = _group_codes()
    groups = {gp: [0, 0, 0, 0] for gp in codes}
    groups["food.meals"] = [3, 1, 4, 3]
    types = {"101": [1, 0, 2, 1], "113": [2, 1, 2, 2]}
    assert validate_site_metrics("s", groups, types, codes) == []
    row = {
        "domain_10m": {"food": [3, 1]},
        "domain_curves_border": {"food": [0] * 10 + [3] * 5 + [4] * 11},
        "domain_curves_point": {"food": [0] * 10 + [1] * 16},
    }
    assert validate_site_metrics("s", groups, types, codes, index_row=row) == []
    row["domain_curves_border"]["food"][15] = 5
    assert any("border_15m" in e for e in validate_site_metrics("s", groups, types, codes, index_row=row))
