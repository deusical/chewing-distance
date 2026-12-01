"""Local, additive arrival histograms for a v3 split release.

Each type has two sparse histograms, boundary then main point. Bin k
counts arrivals in ((k-1)*30, k*30] seconds; bin 0 counts exact zero.
An absent type in a covered domain is zero; an absent domain/site is
unavailable. Consumers must also respect the index's validity horizon.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .graph import WALK_SPEED_MPS, FastGraphSnapper
from .merge_all import _poi_time_min_from_dijkstra

SCHEMA_VERSION = "1.0"
BIN_SECONDS = 30
MAX_SECONDS = 1500
MAX_BIN = MAX_SECONDS // BIN_SECONDS
FILENAME = "metrics_arrivals.json"


def count_arrivals(
    timed_pois: Iterable[tuple[Mapping[str, Any], float, float]],
) -> dict[str, list[list[list[int]]]]:
    """Use the same minute values as the legacy metric computation."""
    counts: dict[int, tuple[Counter[int], Counter[int]]] = {}
    for poi, border_min, point_min in timed_pois:
        if poi.get("rest"):
            continue
        for origin, minutes in enumerate((border_min, point_min)):
            if not math.isfinite(minutes) or not 0 <= minutes <= MAX_SECONDS / 60:
                continue
            # Multiplying by two exactly preserves the minute/half-minute
            # comparisons used by the existing release (no epsilon rounding).
            bucket = math.ceil(minutes * (60 // BIN_SECONDS))
            pair = counts.setdefault(int(poi["t"]), (Counter(), Counter()))
            pair[origin][bucket] += 1
    return {
        str(code): [[[k, n] for k, n in sorted(hist.items())] for hist in pair]
        for code, pair in sorted(counts.items())
    }


def _read_hashed(path: Path, expected: str) -> dict[str, Any]:
    raw = path.read_bytes()
    if hashlib.md5(raw).hexdigest()[:8] != expected:
        raise ValueError(f"{path}: hash differs from index.json")
    return json.loads(raw)


def _site_arrivals(root: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    sid = row["id"]
    directory = root / "sites" / sid
    graph = _read_hashed(directory / "graph.json", row["graph_hash"])
    edges = graph["edges"]
    snapper = FastGraphSnapper(graph["nodes"], edges)
    border = graph["border_origins"][0]
    point = graph["point_presets"][0]
    border_times = snapper.dijkstra(border["seeds"])
    point_times = snapper.dijkstra(point["snap"]["seeds"])
    interior = set(border.get("interior_edges") or [])

    def timed() -> Iterable[tuple[Mapping[str, Any], float, float]]:
        for domain, digest in row["poi_hashes"].items():
            payload = _read_hashed(directory / f"pois.{domain}.json", digest)
            if payload["site_id"] != sid or payload["domain"] != domain:
                raise ValueError(f"{sid}: mismatched POI bundle identity for {domain}")
            for poi in payload["pois"]:
                if not poi.get("rest"):
                    yield (
                        poi,
                        _poi_time_min_from_dijkstra(border_times, edges, poi, interior),
                        _poi_time_min_from_dijkstra(point_times, edges, poi),
                    )

    return {
        "graph_hash": row["graph_hash"],
        "poi_hashes": row["poi_hashes"],
        "types": count_arrivals(timed()),
    }


def _prefix(hist: Sequence[Sequence[int]]) -> list[int]:
    bins = [0] * (MAX_BIN + 1)
    for k, n in hist:
        bins[k] = n
    for k in range(1, len(bins)):
        bins[k] += bins[k - 1]
    return bins


def validate_arrivals(
    payload: Any,
    index: Mapping[str, Any],
    legacy_types: Mapping[str, Any],
    taxonomy: Mapping[str, Any],
) -> list[str]:
    """Check shape, freshness, all four legacy cells and every domain curve minute.

    A partial sidecar is valid; missing sites are unavailable rather than zero.
    """
    errors: list[str] = []
    if not isinstance(payload, dict):
        return [f"{FILENAME}: expected JSON object"]
    expected = {
        "schema_version": SCHEMA_VERSION, "counting": "primary_type",
        "bin_seconds": BIN_SECONDS, "max_seconds": MAX_SECONDS,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            errors.append(f"{FILENAME}: {key} must be {value!r}")
    sites = payload.get("sites")
    if not isinstance(sites, dict):
        return [*errors, f"{FILENAME}: sites must be an object"]
    rows = {row["id"]: row for row in index["sites"] if isinstance(row, dict) and "id" in row}
    domain_by_code = {
        str(t["code"]): domain["domain"]
        for domain in taxonomy["domains"]
        for group in domain["groups"]
        for t in group["types"]
    }
    for sid, site in sites.items():
        prefix = f"[{sid}] {FILENAME}"
        row = rows.get(sid)
        if row is None or not isinstance(site, dict):
            errors.append(f"{prefix}: unknown site or invalid site entry")
            continue
        if site.get("graph_hash") != row.get("graph_hash") or site.get("poi_hashes") != row.get("poi_hashes"):
            errors.append(f"{prefix}: hashes differ from index")
        types = site.get("types")
        if not isinstance(types, dict):
            errors.append(f"{prefix}: types must be an object")
            continue
        domains = row.get("poi_hashes") or {}
        domain_curves = {dom: [[0] * (MAX_BIN + 1) for _ in range(2)] for dom in domains}
        cells: dict[str, list[int]] = {}
        for code, pair in types.items():
            dom = domain_by_code.get(code)
            if dom not in domains:
                errors.append(f"{prefix}: unknown type or uncovered domain for {code}")
                continue
            if not isinstance(pair, list) or len(pair) != 2:
                errors.append(f"{prefix}: {code} must contain two histograms")
                continue
            valid = True
            for hist in pair:
                prev = -1
                if not isinstance(hist, list):
                    valid = False
                    break
                for entry in hist:
                    if (
                        not isinstance(entry, list) or len(entry) != 2
                        or type(entry[0]) is not int or type(entry[1]) is not int
                        or not prev < entry[0] <= MAX_BIN or entry[1] <= 0
                    ):
                        valid = False
                        break
                    prev = entry[0]
            if not valid or not any(pair):
                errors.append(f"{prefix}: invalid sparse histogram for {code}")
                continue
            b, p = map(_prefix, pair)
            cell = [b[20], p[20], b[30], b[25]]
            if any(cell):
                cells[code] = cell
            for origin, curve in enumerate((b, p)):
                for k, n in enumerate(curve):
                    domain_curves[dom][origin][k] += n
        if cells != legacy_types.get(sid):
            errors.append(f"{prefix}: four legacy type cells differ from metrics_types.json")
        for dom, (b, p) in domain_curves.items():
            for origin, curve in (("border", b), ("point", p)):
                if curve[::2] != (row.get(f"domain_curves_{origin}") or {}).get(dom):
                    errors.append(f"{prefix}: {dom} {origin} whole-minute curve differs from index")
    return errors


def build_arrivals(data_dir: Path | str, *, site_ids: Sequence[str] | None = None) -> dict[str, Any]:
    """Generate and validate a sidecar without altering any input release file."""
    root = Path(data_dir)
    index = json.loads((root / "index.json").read_bytes())
    if index.get("schema_version") != "3.0" or index.get("walk_speed_mps") != WALK_SPEED_MPS:
        raise ValueError("build-arrivals requires a v3 split release at the standard walk speed")
    legacy_types = json.loads((root / "metrics_types.json").read_bytes())["types"]
    taxonomy = json.loads((root / "taxonomy.json").read_bytes())
    selected = set(site_ids) if site_ids is not None else None
    unknown = (selected or set()) - {row["id"] for row in index["sites"]}
    if unknown:
        raise ValueError(f"Unknown site IDs: {', '.join(sorted(unknown))}")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "counting": "primary_type",
        "bin_seconds": BIN_SECONDS,
        "max_seconds": MAX_SECONDS,
        "sites": {
            row["id"]: _site_arrivals(root, row)
            for row in index["sites"]
            if selected is None or row["id"] in selected
        },
    }
    errors = validate_arrivals(payload, index, legacy_types, taxonomy)
    if errors:
        raise ValueError("\n".join(errors))
    return payload


def write_arrivals(data_dir: Path | str, *, site_ids: Sequence[str] | None = None) -> Path:
    payload = build_arrivals(data_dir, site_ids=site_ids)
    target = Path(data_dir) / FILENAME
    target.write_bytes(json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n")
    return target
