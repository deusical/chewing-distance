"""Automated QA schema & topological invariant validator for v2.1 and v3.0 datasets."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .conflation import repair_mojibake
from .constants import MAX_POI_SNAP_M, TAXONOMY_DOMAINS
from .geo import dist_to_rings_m
from .graph import WALK_SPEED_MPS, FastGraphSnapper
from .merge_all import DEFAULT_DATA_DIR
from .taxonomy import get_type_by_code, load_taxonomy_manifest

GRAD_ONLY_SITES = frozenset({"ucsf"})
LEGACY_MISNAMED_SLUGS = frozenset({"valparaiso", "catholic_seton", "pacific_lu", "utk_chatt"})
URBAN_BLOCK_ALLOWLIST = frozenset({"pace", "suffolk", "new_school"})

MOJIBAKE_RE = re.compile(
    r"(?:Ã[©¨ª±¼¢¡³º§\xad\x89\x9c\x93\x80]|Â[°¢®]|â€[™˜œ\x9d¦—–‹]|[\x80-\x9f​‎])"
)
_HEX8_RE = re.compile(r"^[0-9a-f]{8}$")

CURVE_KEYS = (
    "curve_border_broad_0_25",
    "curve_point_broad_0_25",
    "curve_border_strict_0_25",
    "curve_point_strict_0_25",
)

REQUIRED_INDEX_ROW_KEYS = (
    "id",
    "name",
    "short_name",
    "city",
    "state",
    "lat",
    "lon",
    "group",
    "primary_border_label",
    "primary_point_label",
    "border_5m_broad",
    "border_10m_broad",
    "border_10m_strict",
    "border_15m_broad",
    "point_5m_broad",
    "point_10m_broad",
    "point_10m_strict",
    "point_15m_broad",
    "border_crow810_broad",
    "point_crow810_broad",
    "border_barrier_lost",
    "point_barrier_lost",
    "indie_pct_10m",
    "unique_brands_10m",
    "valid_until_min",
    "total_pool_pois",
    "ug_enrollment",
    "control",
    "border_10m_per_1k",
    "point_10m_per_1k",
    "hash",
    *CURVE_KEYS,
)

REQUIRED_V3_INDEX_ROW_KEYS = (
    "collection",
    "collections",
    "conference",
    "tags",
    "graph_hash",
    "poi_hashes",
    "domain_10m",
    "domain_curves_border",
    "domain_curves_point",
)

_CORE_INDEX_ROW_KEYS = (
    "id",
    "lat",
    "lon",
    "border_5m_broad",
    "border_10m_broad",
    "border_10m_strict",
    "border_15m_broad",
    "point_5m_broad",
    "point_10m_broad",
    "point_10m_strict",
    "point_15m_broad",
    "border_crow810_broad",
    "point_crow810_broad",
    "border_barrier_lost",
    "point_barrier_lost",
    "indie_pct_10m",
    "total_pool_pois",
    "ug_enrollment",
    "control",
    "border_10m_per_1k",
    "point_10m_per_1k",
    *CURVE_KEYS,
)


def has_mojibake(s: str) -> bool:
    """Return True if `s` contains corrupted UTF-8/Latin-1/CP1252 mojibake, C1 controls, or U+FFFD."""
    if not s:
        return False
    if MOJIBAKE_RE.search(s):
        return True
    return repair_mojibake(s) != s


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


@dataclass
class ValidationReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sites_checked: int = 0
    total_pois: int = 0
    total_nodes: int = 0
    total_edges: int = 0


def _valid_lat_lon(lat: Any, lon: Any) -> bool:
    if not isinstance(lat, (int, float)) or isinstance(lat, bool):
        return False
    if not isinstance(lon, (int, float)) or isinstance(lon, bool):
        return False
    return -90.0 <= float(lat) <= 90.0 and -180.0 <= float(lon) <= 180.0


def _validate_curve_26(sid: str, label: str, curve: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(curve, list) or len(curve) != 26:
        errs.append(
            f"[{sid}] {label} must have length 26 (0..25 min), got "
            f"{type(curve).__name__} len={len(curve) if isinstance(curve, list) else 'N/A'}"
        )
        return errs
    for t in range(26):
        if not _is_nonneg_int(curve[t]):
            errs.append(f"[{sid}] {label}[{t}] must be a non-negative int, got {curve[t]!r}")
            break
        if t < 25 and curve[t] > curve[t + 1]:
            errs.append(f"[{sid}] {label} non-monotonic at t={t}: {curve[t]} > {curve[t + 1]}")
            break
    return errs


def validate_index(index_obj: dict[str, Any]) -> list[str]:
    """Validate `index.json` top-level metadata, uniqueness, monotonicity, and v2.1 / v3.0 invariants."""
    errors: list[str] = []

    if not isinstance(index_obj, dict):
        return ["index.json root must be a JSON object"]

    schema_ver = index_obj.get("schema_version")
    if schema_ver not in ("2.1", "3.0"):
        errors.append(f"index.json schema_version expected '2.1' or '3.0', got {schema_ver!r}")

    walk_mps = index_obj.get("walk_speed_mps")
    if walk_mps is None or abs(float(walk_mps) - WALK_SPEED_MPS) > 1e-6:
        errors.append(f"index.json walk_speed_mps expected {WALK_SPEED_MPS}, got {walk_mps!r}")

    sites = index_obj.get("sites")
    if not isinstance(sites, list) or not sites:
        errors.append("index.json 'sites' must be a non-empty list")
        return errors

    count = index_obj.get("count")
    if count != len(sites):
        errors.append(f"index.json count={count} does not match len(sites)={len(sites)}")

    seen_ids: set[str] = set()
    prev_sort_key: tuple[int, int] | None = None

    for idx, row in enumerate(sites):
        if not isinstance(row, dict):
            errors.append(f"index.json sites[{idx}] is not an object")
            continue

        missing = [k for k in REQUIRED_INDEX_ROW_KEYS if k not in row]
        if missing:
            errors.append(f"index.json sites[{idx}] ({row.get('id', '?')}) missing keys: {missing}")
            if any(k not in row for k in _CORE_INDEX_ROW_KEYS):
                continue

        sid = str(row["id"])
        if not sid:
            errors.append(f"index.json sites[{idx}] has empty id")
        elif sid in LEGACY_MISNAMED_SLUGS:
            errors.append(f"[{sid}] legacy misnamed campus slug is forbidden in index.json")
        elif sid in seen_ids:
            errors.append(f"index.json duplicate site id: {sid!r}")
        seen_ids.add(sid)

        for str_key in ("name", "short_name", "city", "state", "primary_border_label", "primary_point_label"):
            val = row.get(str_key)
            if isinstance(val, str) and has_mojibake(val):
                errors.append(f"[{sid}] mojibake/corrupted string in index.json {str_key}: {val!r}")

        if not _valid_lat_lon(row["lat"], row["lon"]):
            errors.append(f"[{sid}] invalid lat/lon: ({row['lat']}, {row['lon']})")

        sort_key = (int(row["border_10m_broad"]), int(row["point_10m_broad"]))
        if prev_sort_key is not None and sort_key > prev_sort_key:
            errors.append(
                f"[{sid}] index.json not sorted descending by (border_10m_broad, point_10m_broad): "
                f"{sort_key} > {prev_sort_key}"
            )
        prev_sort_key = sort_key

        ug = row["ug_enrollment"]
        if sid in GRAD_ONLY_SITES and ug is not None:
            errors.append(f"[{sid}] graduate-only institution must have ug_enrollment=None, got {ug!r}")
        if ug is None:
            # No denominator (graduate-only schools, most non-school sites): no per-1k rates.
            if row["border_10m_per_1k"] is not None or row["point_10m_per_1k"] is not None:
                errors.append(
                    f"[{sid}] ug_enrollment=None requires null per-1k rates, got "
                    f"({row['border_10m_per_1k']!r}, {row['point_10m_per_1k']!r})"
                )
        elif not isinstance(ug, int) or isinstance(ug, bool) or ug <= 0:
            errors.append(f"[{sid}] ug_enrollment must be a positive integer or None, got {ug!r}")
        else:
            exp_b_1k = round(row["border_10m_broad"] * 1000.0 / ug, 1)
            exp_p_1k = round(row["point_10m_broad"] * 1000.0 / ug, 1)
            if row["border_10m_per_1k"] is None or abs(float(row["border_10m_per_1k"]) - exp_b_1k) > 0.11:
                errors.append(f"[{sid}] border_10m_per_1k={row['border_10m_per_1k']} != expected {exp_b_1k}")
            if row["point_10m_per_1k"] is None or abs(float(row["point_10m_per_1k"]) - exp_p_1k) > 0.11:
                errors.append(f"[{sid}] point_10m_per_1k={row['point_10m_per_1k']} != expected {exp_p_1k}")

        if "unique_brands_10m" in row:
            ub = row["unique_brands_10m"]
            if not _is_nonneg_int(ub) or ub > int(row["border_10m_broad"]):
                errors.append(
                    f"[{sid}] unique_brands_10m={ub!r} out of range [0, {row['border_10m_broad']}]"
                )
        if "valid_until_min" in row:
            vum = row["valid_until_min"]
            if not _is_nonneg_int(vum) or vum > 25:
                errors.append(f"[{sid}] valid_until_min={vum!r} out of range [0, 25]")
        if "hash" in row:
            h = row["hash"]
            if not isinstance(h, str) or not _HEX8_RE.match(h):
                errors.append(f"[{sid}] hash={h!r} must be an 8-character lowercase hex digest")

        indie = float(row["indie_pct_10m"])
        if not (0.0 <= indie <= 100.0):
            errors.append(f"[{sid}] indie_pct_10m out of [0, 100]: {indie}")

        if row["border_barrier_lost"] != max(0, row["border_crow810_broad"] - row["border_10m_broad"]):
            errors.append(f"[{sid}] inconsistent border_barrier_lost={row['border_barrier_lost']}")
        if row["point_barrier_lost"] != max(0, row["point_crow810_broad"] - row["point_10m_broad"]):
            errors.append(f"[{sid}] inconsistent point_barrier_lost={row['point_barrier_lost']}")

        for ck in CURVE_KEYS:
            errors.extend(_validate_curve_26(sid, ck, row[ck]))

        cb_broad = row["curve_border_broad_0_25"]
        cb_strict = row["curve_border_strict_0_25"]
        cp_broad = row["curve_point_broad_0_25"]
        cp_strict = row["curve_point_strict_0_25"]

        if isinstance(cb_broad, list) and len(cb_broad) == 26 and isinstance(cb_strict, list) and len(cb_strict) == 26:
            for t in range(26):
                if _is_nonneg_int(cb_strict[t]) and _is_nonneg_int(cb_broad[t]) and cb_strict[t] > cb_broad[t]:
                    errors.append(f"[{sid}] border strict > broad at t={t}: {cb_strict[t]} > {cb_broad[t]}")
                    break
            if row["border_5m_broad"] != cb_broad[5]:
                errors.append(f"[{sid}] border_5m_broad={row['border_5m_broad']} != curve[5]={cb_broad[5]}")
            if row["border_10m_broad"] != cb_broad[10]:
                errors.append(f"[{sid}] border_10m_broad={row['border_10m_broad']} != curve[10]={cb_broad[10]}")
            if row["border_15m_broad"] != cb_broad[15]:
                errors.append(f"[{sid}] border_15m_broad={row['border_15m_broad']} != curve[15]={cb_broad[15]}")
            if row["border_10m_strict"] != cb_strict[10]:
                errors.append(f"[{sid}] border_10m_strict={row['border_10m_strict']} != strict_curve[10]={cb_strict[10]}")
            if _is_nonneg_int(cb_broad[25]) and cb_broad[25] > row["total_pool_pois"]:
                errors.append(f"[{sid}] curve_border_broad_0_25[25]={cb_broad[25]} > total_pool_pois={row['total_pool_pois']}")

        if isinstance(cp_broad, list) and len(cp_broad) == 26 and isinstance(cp_strict, list) and len(cp_strict) == 26:
            for t in range(26):
                if _is_nonneg_int(cp_strict[t]) and _is_nonneg_int(cp_broad[t]) and cp_strict[t] > cp_broad[t]:
                    errors.append(f"[{sid}] point strict > broad at t={t}: {cp_strict[t]} > {cp_broad[t]}")
                    break
            if row["point_5m_broad"] != cp_broad[5]:
                errors.append(f"[{sid}] point_5m_broad={row['point_5m_broad']} != curve[5]={cp_broad[5]}")
            if row["point_10m_broad"] != cp_broad[10]:
                errors.append(f"[{sid}] point_10m_broad={row['point_10m_broad']} != curve[10]={cp_broad[10]}")
            if row["point_15m_broad"] != cp_broad[15]:
                errors.append(f"[{sid}] point_15m_broad={row['point_15m_broad']} != curve[15]={cp_broad[15]}")
            if row["point_10m_strict"] != cp_strict[10]:
                errors.append(f"[{sid}] point_10m_strict={row['point_10m_strict']} != strict_curve[10]={cp_strict[10]}")
            if _is_nonneg_int(cp_broad[25]) and cp_broad[25] > row["total_pool_pois"]:
                errors.append(f"[{sid}] curve_point_broad_0_25[25]={cp_broad[25]} > total_pool_pois={row['total_pool_pois']}")

        if schema_ver == "3.0":
            missing_v3 = [k for k in REQUIRED_V3_INDEX_ROW_KEYS if k not in row]
            if missing_v3:
                errors.append(f"index.json sites[{idx}] ({sid}) missing v3 keys: {missing_v3}")
                continue

            col = row["collection"]
            if not isinstance(col, str) or not col or has_mojibake(col):
                errors.append(f"[{sid}] invalid v3 collection={col!r}")

            cols = row["collections"]
            if (
                not isinstance(cols, list)
                or not cols
                or not all(isinstance(c, str) and bool(c) for c in cols)
                or (isinstance(col, str) and col not in cols)
            ):
                errors.append(f"[{sid}] v3 collections={cols!r} must be a non-empty list[str] containing {col!r}")

            conf = row["conference"]
            if conf is not None and (not isinstance(conf, str) or has_mojibake(conf)):
                errors.append(f"[{sid}] v3 conference={conf!r} must be str or None")

            tags = row["tags"]
            if not isinstance(tags, list) or not all(isinstance(t, str) and not has_mojibake(t) for t in tags):
                errors.append(f"[{sid}] v3 tags={tags!r} must be list[str]")

            gh = row["graph_hash"]
            if not isinstance(gh, str) or not _HEX8_RE.match(gh):
                errors.append(f"[{sid}] graph_hash={gh!r} must be an 8-character lowercase hex digest")

            ph = row["poi_hashes"]
            if not isinstance(ph, dict) or not ph or "food" not in ph:
                errors.append(f"[{sid}] poi_hashes={ph!r} must be a non-empty dict containing 'food'")
                ph_keys: set[str] = set()
            else:
                ph_keys = set(ph.keys())
                bad_doms = sorted(ph_keys - set(TAXONOMY_DOMAINS))
                if bad_doms:
                    errors.append(f"[{sid}] poi_hashes has unknown taxonomy domains: {bad_doms}")
                for d_key, d_hash in ph.items():
                    if not isinstance(d_hash, str) or not _HEX8_RE.match(d_hash):
                        errors.append(
                            f"[{sid}] poi_hashes[{d_key!r}]={d_hash!r} must be an 8-character lowercase hex digest"
                        )

            d10 = row["domain_10m"]
            if not isinstance(d10, dict):
                errors.append(f"[{sid}] domain_10m must be a dict")
            else:
                missing_d10 = sorted(ph_keys - set(d10.keys()))
                if missing_d10:
                    errors.append(f"[{sid}] domain_10m missing poi_hashes domains: {missing_d10}")
                unknown_d10 = sorted(set(d10.keys()) - set(TAXONOMY_DOMAINS))
                if unknown_d10:
                    errors.append(f"[{sid}] domain_10m has unknown taxonomy domains: {unknown_d10}")
                for d_key, pair in d10.items():
                    if (
                        not isinstance(pair, list)
                        or len(pair) != 2
                        or not _is_nonneg_int(pair[0])
                        or not _is_nonneg_int(pair[1])
                    ):
                        errors.append(f"[{sid}] domain_10m[{d_key!r}]={pair!r} must be [b10, p10] non-negative ints")
                if d10.get("food") != [row["border_10m_broad"], row["point_10m_broad"]]:
                    errors.append(
                        f"[{sid}] domain_10m['food']={d10.get('food')!r} != "
                        f"[{row['border_10m_broad']}, {row['point_10m_broad']}]"
                    )

            dcb = row["domain_curves_border"]
            dcp = row["domain_curves_point"]
            for field_name, dc_map, d10_idx, exp_food_curve in (
                ("domain_curves_border", dcb, 0, cb_broad),
                ("domain_curves_point", dcp, 1, cp_broad),
            ):
                if not isinstance(dc_map, dict):
                    errors.append(f"[{sid}] {field_name} must be a dict")
                    continue
                missing_dc = sorted(ph_keys - set(dc_map.keys()))
                if missing_dc:
                    errors.append(f"[{sid}] {field_name} missing poi_hashes domains: {missing_dc}")
                unknown_dc = sorted(set(dc_map.keys()) - set(TAXONOMY_DOMAINS))
                if unknown_dc:
                    errors.append(f"[{sid}] {field_name} has unknown taxonomy domains: {unknown_dc}")
                for d_key, d_curve in dc_map.items():
                    c_errs = _validate_curve_26(sid, f"{field_name}[{d_key!r}]", d_curve)
                    errors.extend(c_errs)
                    if (
                        not c_errs
                        and isinstance(d10, dict)
                        and isinstance(d10.get(d_key), list)
                        and len(d10[d_key]) == 2
                        and d_curve[10] != d10[d_key][d10_idx]
                    ):
                        errors.append(
                            f"[{sid}] {field_name}[{d_key!r}][10]={d_curve[10]} != "
                            f"domain_10m[{d_key!r}][{d10_idx}]={d10[d_key][d10_idx]}"
                        )
                if dc_map.get("food") != exp_food_curve:
                    errors.append(f"[{sid}] {field_name}['food'] does not match legacy food broad curve")

    return errors


def _validate_graph_topology(
    graph_obj: dict[str, Any],
    index_row: dict[str, Any] | None = None,
    max_preset_snap_m: float = 350.0,
) -> tuple[list[str], bool]:
    """
    Shared validator for walk-network `nodes`, `edges`, `point_presets`, and `border_origins`.
    Returns `(errors, p0_inside_b0)`.
    """
    errors: list[str] = []
    sid = str(graph_obj.get("id") or "<unknown>")
    if sid in LEGACY_MISNAMED_SLUGS:
        errors.append(f"[{sid}] legacy misnamed campus slug is forbidden")
    if index_row is not None and sid != str(index_row.get("id")):
        errors.append(f"[{sid}] site id mismatch with index row id={index_row.get('id')!r}")
    if sid in GRAD_ONLY_SITES and "ug_enrollment" in graph_obj and graph_obj["ug_enrollment"] is not None:
        errors.append(
            f"[{sid}] graduate-only site bundle must have ug_enrollment=None, got {graph_obj['ug_enrollment']!r}"
        )

    nodes = graph_obj.get("nodes")
    edges = graph_obj.get("edges")
    if not isinstance(nodes, list) or not nodes:
        errors.append(f"[{sid}] 'nodes' must be a non-empty list")
        return errors, False
    if not isinstance(edges, list) or not edges:
        errors.append(f"[{sid}] 'edges' must be a non-empty list")
        return errors, False

    num_nodes = len(nodes)
    num_edges = len(edges)

    for nidx, npt in enumerate(nodes):
        if not isinstance(npt, list) or len(npt) != 2 or not _valid_lat_lon(npt[0], npt[1]):
            errors.append(f"[{sid}] invalid node[{nidx}]: {npt!r}")
            break

    for eidx, e in enumerate(edges):
        if not isinstance(e, list) or len(e) not in (5, 6):
            errors.append(f"[{sid}] invalid edge[{eidx}] structure: {e!r}")
            break
        u, v, dm, ts, via = e[0], e[1], e[2], e[3], e[4]
        if (
            not _is_nonneg_int(u)
            or not _is_nonneg_int(v)
            or not (0 <= u < num_nodes)
            or not (0 <= v < num_nodes)
        ):
            errors.append(f"[{sid}] edge[{eidx}] node index out of range [0, {num_nodes}): u={u}, v={v}")
            break
        if u == v:
            errors.append(f"[{sid}] edge[{eidx}] self-loop u == v == {u}")
            break
        if float(dm) < 0.0 or float(ts) < 0.0:
            errors.append(f"[{sid}] edge[{eidx}] negative dist/time: dm={dm}, ts={ts}")
            break
        if not isinstance(via, list):
            errors.append(f"[{sid}] edge[{eidx}] 'via' must be a list")
            break

    presets = graph_obj.get("point_presets")
    if not isinstance(presets, list) or not presets:
        errors.append(f"[{sid}] 'point_presets' must be a non-empty list")
    else:
        seen_pids: set[str] = set()
        for pr in presets:
            pid = str(pr.get("id") or "")
            if not pid or pid in seen_pids:
                errors.append(f"[{sid}] duplicate or empty point_preset id={pid!r}")
            seen_pids.add(pid)
            if not _valid_lat_lon(pr.get("lat"), pr.get("lon")):
                errors.append(f"[{sid}] preset {pid!r} has invalid lat/lon")
            snap = pr.get("snap")
            if not isinstance(snap, dict):
                errors.append(f"[{sid}] preset {pid!r} missing 'snap' dict")
                continue
            se = snap.get("edge_idx")
            sf = snap.get("frac_from_u")
            sd = snap.get("snap_dist_m")
            seeds = snap.get("seeds")
            if not _is_nonneg_int(se) or not (0 <= se < num_edges):
                errors.append(f"[{sid}] preset {pid!r} invalid snap.edge_idx={se!r}")
            if sf is None or not (0.0 <= float(sf) <= 1.0):
                errors.append(f"[{sid}] preset {pid!r} invalid snap.frac_from_u={sf!r}")
            if sd is None or not (0.0 <= float(sd) <= max_preset_snap_m):
                errors.append(
                    f"[{sid}] preset {pid!r} snap_dist_m={sd!r} exceeds max_preset_snap_m={max_preset_snap_m}"
                )
            if not isinstance(seeds, list) or not seeds:
                errors.append(f"[{sid}] preset {pid!r} has empty snap.seeds")
            else:
                for s in seeds:
                    if (
                        not isinstance(s, list)
                        or len(s) != 3
                        or not _is_nonneg_int(s[0])
                        or not (0 <= s[0] < num_nodes)
                        or float(s[1]) < 0.0
                        or float(s[2]) < 0.0
                    ):
                        errors.append(f"[{sid}] preset {pid!r} invalid seed entry {s!r}")
                        break

    borders = graph_obj.get("border_origins")
    if not isinstance(borders, list) or not borders:
        errors.append(f"[{sid}] 'border_origins' must be a non-empty list")
    else:
        seen_bids: set[str] = set()
        for bo in borders:
            bid = str(bo.get("id") or "")
            if not bid or bid in seen_bids:
                errors.append(f"[{sid}] duplicate or empty border_origin id={bid!r}")
            seen_bids.add(bid)
            if bo.get("osm_id") == "urban_core_block" and sid not in URBAN_BLOCK_ALLOWLIST:
                errors.append(
                    f"[{sid}] border {bid!r} uses 'urban_core_block' fallback outside URBAN_BLOCK_ALLOWLIST"
                )
            rings = bo.get("rings")
            if not isinstance(rings, list) or not rings or not all(isinstance(r, list) and len(r) >= 4 for r in rings):
                errors.append(f"[{sid}] border {bid!r} must have valid closed polygon rings")
            seeds = bo.get("seeds")
            if not isinstance(seeds, list) or not seeds:
                errors.append(f"[{sid}] border {bid!r} has empty seeds")
            else:
                for s in seeds:
                    if (
                        not isinstance(s, list)
                        or len(s) != 3
                        or not _is_nonneg_int(s[0])
                        or not (0 <= s[0] < num_nodes)
                        or float(s[1]) < 0.0
                        or float(s[2]) < 0.0
                    ):
                        errors.append(f"[{sid}] border {bid!r} invalid seed {s!r}")
                        break
            for ie in bo.get("interior_edges") or []:
                if not _is_nonneg_int(ie) or not (0 <= ie < num_edges):
                    errors.append(f"[{sid}] border {bid!r} invalid interior_edge index {ie!r}")
                    break
            for ce in bo.get("crossing_edges") or []:
                if (
                    not isinstance(ce, list)
                    or len(ce) != 5
                    or not _is_nonneg_int(ce[0])
                    or not (0 <= ce[0] < num_edges)
                    or not (0.0 <= float(ce[1]) <= 1.0)
                    or ce[2] not in (-1, 1)
                ):
                    errors.append(f"[{sid}] border {bid!r} invalid crossing_edge {ce!r}")
                    break

    p0_inside_b0 = (
        isinstance(presets, list)
        and bool(presets)
        and isinstance(borders, list)
        and bool(borders)
        and _valid_lat_lon(presets[0].get("lat"), presets[0].get("lon"))
        and isinstance(borders[0].get("rings"), list)
        and bool(borders[0]["rings"])
        and dist_to_rings_m(float(presets[0]["lat"]), float(presets[0]["lon"]), borders[0]["rings"]) == 0.0
    )
    return errors, p0_inside_b0


def _validate_poi_records(
    sid: str,
    pois: list[Any],
    num_edges: int,
    seen_poi_ids: set[str],
    *,
    v3_domain: str | None = None,
    max_poi_snap_m: float | None = MAX_POI_SNAP_M,
) -> tuple[list[str], int]:
    """Validate a list of POI records for v2 monolithic bundles or v3 `pois.<domain>.json` files."""
    errors: list[str] = []
    unrest_count = 0
    allowed_cats = (
        ("strict", "broad")
        if (v3_domain is None or v3_domain == "food")
        else ("strict", "broad", *TAXONOMY_DOMAINS)
    )

    for p in pois:
        if not isinstance(p, dict):
            errors.append(f"[{sid}] POI entry must be a dict, got {type(p).__name__}")
            break
        pid = str(p.get("id") or "")
        if not pid or pid in seen_poi_ids:
            errors.append(f"[{sid}] duplicate or empty poi id={pid!r}")
            break
        seen_poi_ids.add(pid)
        if not p.get("name"):
            errors.append(f"[{sid}] poi {pid!r} has empty name")
            break
        if has_mojibake(str(p["name"])):
            errors.append(f"[{sid}] poi {pid!r} name contains mojibake/corrupted chars: {p['name']!r}")
            break
        if p.get("cuisine") and has_mojibake(str(p["cuisine"])):
            errors.append(f"[{sid}] poi {pid!r} cuisine contains mojibake/corrupted chars: {p['cuisine']!r}")
            break
        if p.get("addr") and has_mojibake(str(p["addr"])):
            errors.append(f"[{sid}] poi {pid!r} addr contains mojibake/corrupted chars: {p['addr']!r}")
            break
        if p.get("cat") not in allowed_cats:
            errors.append(f"[{sid}] poi {pid!r} invalid cat={p.get('cat')!r}")
            break
        if not isinstance(p.get("src"), list) or not p["src"]:
            errors.append(f"[{sid}] poi {pid!r} must have non-empty src list")
            break
        pe, pf, psd = p.get("e"), p.get("f"), p.get("sd")
        if not _is_nonneg_int(pe) or not (0 <= pe < num_edges):
            errors.append(f"[{sid}] poi {pid!r} invalid edge index e={pe!r}")
            break
        if pf is None or not (0.0 <= float(pf) <= 1.0):
            errors.append(f"[{sid}] poi {pid!r} invalid fraction f={pf!r}")
            break
        if psd is None or float(psd) < 0.0:
            errors.append(f"[{sid}] poi {pid!r} negative snap dist sd={psd!r}")
            break
        if max_poi_snap_m is not None and float(psd) > max_poi_snap_m:
            errors.append(
                f"[{sid}] poi {pid!r} snap dist sd={psd!r} exceeds max_poi_snap_m={max_poi_snap_m}"
            )
            break

        if v3_domain is not None:
            t_code = p.get("t")
            if not _is_nonneg_int(t_code) or not (100 <= t_code <= 799):
                errors.append(f"[{sid}] poi {pid!r} invalid taxonomy code t={t_code!r}")
                break
            tt = get_type_by_code(t_code)
            if tt is None or tt.domain != v3_domain:
                errors.append(
                    f"[{sid}] poi {pid!r} taxonomy code t={t_code!r} not valid for domain {v3_domain!r}"
                )
                break
            if "t2" in p and p["t2"] is not None:
                t2_code = p["t2"]
                if (
                    not _is_nonneg_int(t2_code)
                    or not (100 <= t2_code <= 799)
                    or get_type_by_code(t2_code) is None
                    or t2_code == t_code
                ):
                    errors.append(f"[{sid}] poi {pid!r} invalid secondary taxonomy code t2={t2_code!r}")
                    break

        if not p.get("rest"):
            unrest_count += 1

    return errors, unrest_count


def validate_site_bundle(
    site_obj: dict[str, Any],
    index_row: dict[str, Any] | None = None,
    max_preset_snap_m: float = 350.0,
    max_poi_snap_m: float | None = None,
) -> list[str]:
    """Validate an individual v2.1 `sites/<id>.json` graph, presets, borders, and POI snaps."""
    if not isinstance(site_obj, dict):
        return ["Site bundle root must be a JSON object"]

    sid = str(site_obj.get("id") or "<unknown>")
    errors, p0_inside_b0 = _validate_graph_topology(
        site_obj,
        index_row=index_row,
        max_preset_snap_m=max_preset_snap_m,
    )
    nodes = site_obj.get("nodes")
    edges = site_obj.get("edges")
    if not isinstance(nodes, list) or not nodes or not isinstance(edges, list) or not edges:
        return errors

    num_edges = len(edges)
    pois = site_obj.get("pois")
    if not isinstance(pois, list):
        errors.append(f"[{sid}] 'pois' must be a list")
    else:
        poi_errs, unrest_count = _validate_poi_records(
            sid, pois, num_edges, set(), max_poi_snap_m=max_poi_snap_m
        )
        errors.extend(poi_errs)
        if index_row is not None and unrest_count != index_row.get("total_pool_pois"):
            errors.append(
                f"[{sid}] unrestricted POI count ({unrest_count}) != index total_pool_pois ({index_row.get('total_pool_pois')})"
            )

    # Topological containment monotonicity: if point_presets[0] lies inside border_origins[0],
    # walking from the perimeter/interior must reach at least as many 10-min POIs as from point_presets[0].
    if p0_inside_b0:
        p0 = site_obj["point_presets"][0]
        b0 = site_obj["border_origins"][0]
        if index_row is not None and "border_10m_broad" in index_row and "point_10m_broad" in index_row:
            b10 = int(index_row["border_10m_broad"])
            p10 = int(index_row["point_10m_broad"])
            if b10 < p10:
                errors.append(
                    f"[{sid}] border_10m_broad ({b10}) < point_10m_broad ({p10}) while point_presets[0] lies inside border_origins[0]"
                )
        elif (
            isinstance(pois, list)
            and pois
            and isinstance(b0.get("seeds"), list)
            and b0["seeds"]
            and isinstance(p0.get("snap"), dict)
            and isinstance(p0["snap"].get("seeds"), list)
            and p0["snap"]["seeds"]
        ):
            unrest = [p for p in pois if isinstance(p, dict) and not p.get("rest")]
            snapper = FastGraphSnapper(nodes, edges)
            b_times = snapper.eval_times_min(b0["seeds"], unrest, set(b0.get("interior_edges") or []))
            p_times = snapper.eval_times_min(p0["snap"]["seeds"], unrest, None)
            b10 = sum(1 for t in b_times if t <= 10.0)
            p10 = sum(1 for t in p_times if t <= 10.0)
            if b10 < p10:
                errors.append(
                    f"[{sid}] border_10m_broad ({b10}) < point_10m_broad ({p10}) while point_presets[0] lies inside border_origins[0]"
                )

    return errors


def _load_and_validate_lf_json_dict(path: Path, label: str, errors: list[str]) -> dict[str, Any] | None:
    if not path.is_file():
        errors.append(f"Missing {label} at {path}")
        return None
    try:
        raw_bytes = path.read_bytes()
        if b"\r\n" in raw_bytes:
            errors.append(f"{label} contains CRLF line endings instead of canonical LF")
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"Failed to parse {label} at {path}: {exc}")
        return None
    if not isinstance(parsed, dict):
        errors.append(f"{label} root must be a JSON object")
        return None
    return parsed


METRICS_SCHEMA_VERSION = "3.1"
METRICS_COUNTING = "primary_type"


def _is_metric_cell(val: Any) -> bool:
    return isinstance(val, list) and len(val) == 4 and all(_is_nonneg_int(x) for x in val)


def validate_site_metrics(
    sid: str,
    site_groups: Any,
    site_types: Any,
    group_codes: dict[str, list[int]],
    *,
    index_row: dict[str, Any] | None = None,
) -> list[str]:
    """
    Check one campus's primary-type metrics (`metrics_types.json` + `metrics_groups.json`, schema 3.1):

      - type keys are taxonomy leaf codes, sorted, each `[b10, p10, b15, lunch]` non-negative ints
        with `b10 <= lunch <= b15`, and no all-zero entries (the file is sparse);
      - every group equals the exact sum of its leaf types (types -> group invariant);
      - when `index_row` is given, every domain's sum over its groups equals the index domain values:
        `b10 == domain_curves_border[dom][10] == domain_10m[dom][0]`, `p10 == domain_10m[dom][1]`
        (== `domain_curves_point[dom][10]`) and `b15 == domain_curves_border[dom][15]`.
    """
    errors: list[str] = []
    valid_codes = {c for codes in group_codes.values() for c in codes}

    if not isinstance(site_types, dict):
        return [f"[{sid}] metrics_types.json site entry must be a JSON object"]
    if list(site_types) != sorted(site_types):
        errors.append(f"[{sid}] metrics_types.json type keys are not sorted")

    clean_types: dict[int, list[int]] = {}
    for key, cell in site_types.items():
        if not (isinstance(key, str) and key.isdigit() and int(key) in valid_codes):
            errors.append(f"[{sid}] metrics_types.json unknown taxonomy type code {key!r}")
            continue
        if not _is_metric_cell(cell):
            errors.append(
                f"[{sid}] metrics_types.json[{key!r}]={cell!r} must be "
                f"[border_10m, point_10m, border_15m, lunch] non-negative ints"
            )
            continue
        b10, _p10, b15, lunch = cell
        if not (b10 <= lunch <= b15):
            errors.append(
                f"[{sid}] metrics_types.json[{key!r}]={cell!r} non-monotonic: expected b10 <= lunch <= b15"
            )
        if not any(cell):
            errors.append(f"[{sid}] metrics_types.json[{key!r}] is all-zero; zero entries must be omitted")
        clean_types[int(key)] = cell

    if not isinstance(site_groups, dict):
        return errors

    dom_sums: dict[str, list[int]] = {}
    for gp, codes in group_codes.items():
        g_cell = site_groups.get(gp)
        if not _is_metric_cell(g_cell):
            continue  # shape errors are reported by the metrics_groups.json checks
        expected = [0, 0, 0, 0]
        for code in codes:
            cell = clean_types.get(code)
            if cell is not None:
                for i in range(4):
                    expected[i] += cell[i]
        if g_cell != expected:
            errors.append(f"[{sid}] metrics_groups.json[{gp!r}]={g_cell!r} != sum of its types {expected!r}")
        acc = dom_sums.setdefault(gp.split(".", 1)[0], [0, 0, 0, 0])
        for i in range(4):
            acc[i] += g_cell[i]

    if index_row is not None:
        d10 = index_row.get("domain_10m") if isinstance(index_row.get("domain_10m"), dict) else {}
        dcb = index_row.get("domain_curves_border") if isinstance(index_row.get("domain_curves_border"), dict) else {}
        dcp = index_row.get("domain_curves_point") if isinstance(index_row.get("domain_curves_point"), dict) else {}
        for dom, acc in sorted(dom_sums.items()):
            cb = dcb[dom] if isinstance(dcb.get(dom), list) and len(dcb[dom]) == 26 else None
            cp = dcp[dom] if isinstance(dcp.get(dom), list) and len(dcp[dom]) == 26 else None
            m10 = d10[dom] if isinstance(d10.get(dom), list) and len(d10[dom]) == 2 else [0, 0]
            exp_b10 = cb[10] if cb is not None else m10[0]
            exp_b15 = cb[15] if cb is not None else 0
            exp_p10 = cp[10] if cp is not None else m10[1]
            if acc[0] != exp_b10 or acc[0] != m10[0]:
                errors.append(
                    f"[{sid}] {dom} sum of groups border_10m ({acc[0]}) != index domain border 10m "
                    f"(curve={exp_b10}, domain_10m={m10[0]})"
                )
            if acc[1] != exp_p10 or acc[1] != m10[1]:
                errors.append(
                    f"[{sid}] {dom} sum of groups point_10m ({acc[1]}) != index domain point 10m "
                    f"(curve={exp_p10}, domain_10m={m10[1]})"
                )
            if acc[2] != exp_b15:
                errors.append(
                    f"[{sid}] {dom} sum of groups border_15m ({acc[2]}) != "
                    f"domain_curves_border[{dom!r}][15] ({exp_b15})"
                )
    return errors


def validate_data_dir(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    max_preset_snap_m: float = 350.0,
    max_poi_snap_m: float | None = MAX_POI_SNAP_M,
    *,
    allow_subset: bool = False,
) -> ValidationReport:
    """Validate `data_dir / 'index.json'` and all referenced v2.1 or v3.0 site bundles."""
    root = Path(data_dir)
    index_path = root / "index.json"
    sites_dir = root / "sites"

    if not index_path.exists():
        return ValidationReport(ok=False, errors=[f"Missing index.json at {index_path}"])

    try:
        index_obj = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ValidationReport(ok=False, errors=[f"Failed to parse {index_path}: {exc}"])

    errors = validate_index(index_obj)
    sites = index_obj.get("sites") if isinstance(index_obj, dict) else []
    if not isinstance(sites, list):
        return ValidationReport(ok=False, errors=errors)

    schema_ver = index_obj.get("schema_version") if isinstance(index_obj, dict) else None
    index_ids = {str(r["id"]) for r in sites if isinstance(r, dict) and "id" in r}

    sites_checked = 0
    total_pois = 0
    total_nodes = 0
    total_edges = 0

    if sites_dir.is_dir():
        for legacy_slug in sorted(LEGACY_MISNAMED_SLUGS):
            stale_file = sites_dir / f"{legacy_slug}.json"
            if stale_file.exists():
                errors.append(f"[{legacy_slug}] stale legacy misnamed site bundle still exists at {stale_file}")
            stale_dir = sites_dir / legacy_slug
            if stale_dir.exists():
                errors.append(f"[{legacy_slug}] stale legacy misnamed site directory still exists at {stale_dir}")

    if schema_ver == "3.0":
        _load_and_validate_lf_json_dict(root / "collections.json", "collections.json", errors)
        tax_obj = _load_and_validate_lf_json_dict(root / "taxonomy.json", "taxonomy.json", errors)
        mg_obj = _load_and_validate_lf_json_dict(root / "metrics_groups.json", "metrics_groups.json", errors)
        mt_obj = _load_and_validate_lf_json_dict(root / "metrics_types.json", "metrics_types.json", errors)

        if tax_obj is not None and isinstance(tax_obj.get("domains"), list):
            expected_group_paths = [
                str(g["path"])
                for d in tax_obj["domains"]
                if isinstance(d, dict)
                for g in (d.get("groups") or [])
                if isinstance(g, dict) and "path" in g
            ]
            if len(expected_group_paths) != 17:
                errors.append(
                    f"taxonomy.json expected 17 taxonomy groups, got {len(expected_group_paths)}"
                )
        else:
            fallback_tax = load_taxonomy_manifest()
            expected_group_paths = [
                str(g["path"]) for d in fallback_tax["domains"] for g in d["groups"]
            ]

        tax_for_codes = (
            tax_obj if tax_obj is not None and isinstance(tax_obj.get("domains"), list) else load_taxonomy_manifest()
        )
        group_codes: dict[str, list[int]] = {
            str(g["path"]): [int(t["code"]) for t in (g.get("types") or []) if isinstance(t, dict) and "code" in t]
            for d in tax_for_codes["domains"]
            if isinstance(d, dict)
            for g in (d.get("groups") or [])
            if isinstance(g, dict) and "path" in g
        }

        mt_types: dict[str, Any] | None = None
        for label, obj in (("metrics_groups.json", mg_obj), ("metrics_types.json", mt_obj)):
            if obj is None:
                continue
            if obj.get("schema_version") != METRICS_SCHEMA_VERSION:
                errors.append(
                    f"{label} schema_version expected {METRICS_SCHEMA_VERSION!r}, got {obj.get('schema_version')!r}"
                )
            if obj.get("counting") != METRICS_COUNTING:
                errors.append(f"{label} counting expected {METRICS_COUNTING!r}, got {obj.get('counting')!r}")
        if mt_obj is not None:
            if not isinstance(mt_obj.get("types"), dict):
                errors.append("metrics_types.json 'types' must be a JSON object")
            else:
                mt_types = mt_obj["types"]

        # Optional sidecar: local pilots may be partial; production requires full coverage.
        from .arrivals import FILENAME, validate_arrivals

        if (root / FILENAME).is_file():
            arrivals_obj = _load_and_validate_lf_json_dict(root / FILENAME, FILENAME, errors)
            if arrivals_obj is not None and mt_types is not None:
                errors.extend(validate_arrivals(arrivals_obj, index_obj, mt_types, tax_for_codes))

        from .catalog import FILENAME as CATALOG_FILE, validate_catalog

        if (root / CATALOG_FILE).is_file():
            catalog_obj = _load_and_validate_lf_json_dict(root / CATALOG_FILE, CATALOG_FILE, errors)
            if catalog_obj is not None:
                errors.extend(validate_catalog(root, catalog_obj, index_obj))

        mg_groups: dict[str, Any] | None = None
        if mg_obj is not None:
            if not isinstance(mg_obj.get("groups"), dict):
                errors.append("metrics_groups.json 'groups' must be a JSON object")
            else:
                mg_groups = mg_obj["groups"]

        for row in sites:
            if not isinstance(row, dict) or "id" not in row:
                continue
            sid = str(row["id"])
            site_subdir = sites_dir / sid
            graph_file = site_subdir / "graph.json"
            if not graph_file.exists():
                if allow_subset:
                    continue
                errors.append(f"[{sid}] missing v3 graph bundle {graph_file}")
                continue

            try:
                graph_bytes = graph_file.read_bytes()
                if b"\r\n" in graph_bytes:
                    errors.append(
                        f"[{sid}] graph.json contains CRLF line endings instead of canonical LF"
                    )
                actual_gh = hashlib.md5(graph_bytes).hexdigest()[:8]
                if "graph_hash" in row and row["graph_hash"] != actual_gh:
                    errors.append(
                        f"[{sid}] index graph_hash={row['graph_hash']!r} != actual graph.json md5[:8]={actual_gh!r}"
                    )
                graph_obj = json.loads(graph_bytes.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                errors.append(f"[{sid}] failed to parse {graph_file}: {exc}")
                continue

            if not isinstance(graph_obj, dict):
                errors.append(f"[{sid}] graph.json root must be a JSON object")
                continue
            if "pois" in graph_obj:
                errors.append(f"[{sid}] v3 graph.json must not contain 'pois' key")

            g_errs, p0_inside_b0 = _validate_graph_topology(
                graph_obj, index_row=row, max_preset_snap_m=max_preset_snap_m
            )
            errors.extend(g_errs)
            num_nodes = len(graph_obj.get("nodes") or []) if isinstance(graph_obj.get("nodes"), list) else 0
            num_edges = len(graph_obj.get("edges") or []) if isinstance(graph_obj.get("edges"), list) else 0
            total_nodes += num_nodes
            total_edges += num_edges

            if mg_groups is not None:
                site_mg = mg_groups.get(sid)
                if not isinstance(site_mg, dict):
                    errors.append(f"[{sid}] missing site entry in metrics_groups.json")
                else:
                    for gp in expected_group_paths:
                        if gp not in site_mg:
                            errors.append(f"[{sid}] metrics_groups.json missing group {gp!r}")
                            break
                        g_pair = site_mg[gp]
                        if not _is_metric_cell(g_pair):
                            errors.append(
                                f"[{sid}] metrics_groups.json[{gp!r}]={g_pair!r} must be [border_10m, point_10m, border_15m, lunch] non-negative ints"
                            )
                            break
                        b10, p10, b15, lunch = g_pair
                        if not (b10 <= lunch <= b15):
                            errors.append(
                                f"[{sid}] metrics_groups.json[{gp!r}]={g_pair!r} non-monotonic: expected b10 <= lunch <= b15"
                            )
                            break
                        if p0_inside_b0 and g_pair[0] < g_pair[1]:
                            errors.append(
                                f"[{sid}] metrics_groups.json[{gp!r}] border ({g_pair[0]}) < point ({g_pair[1]}) "
                                f"while point_presets[0] lies inside border_origins[0]"
                            )
                            break

            poi_hashes = row.get("poi_hashes") if isinstance(row.get("poi_hashes"), dict) else {}
            dom_10m = row.get("domain_10m") if isinstance(row.get("domain_10m"), dict) else {}
            dom_cb = row.get("domain_curves_border") if isinstance(row.get("domain_curves_border"), dict) else {}
            dom_cp = row.get("domain_curves_point") if isinstance(row.get("domain_curves_point"), dict) else {}
            seen_poi_ids: set[str] = set()

            for dom, expected_ph in poi_hashes.items():
                pfile = site_subdir / f"pois.{dom}.json"
                if not pfile.is_file():
                    errors.append(f"[{sid}] missing domain POI file {pfile}")
                    continue
                try:
                    p_bytes = pfile.read_bytes()
                    if b"\r\n" in p_bytes:
                        errors.append(
                            f"[{sid}] {pfile.name} contains CRLF line endings instead of canonical LF"
                        )
                    actual_ph = hashlib.md5(p_bytes).hexdigest()[:8]
                    if expected_ph != actual_ph:
                        errors.append(
                            f"[{sid}] index poi_hashes[{dom!r}]={expected_ph!r} != actual {pfile.name} md5[:8]={actual_ph!r}"
                        )
                    p_obj = json.loads(p_bytes.decode("utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    errors.append(f"[{sid}] failed to parse {pfile}: {exc}")
                    continue

                if not isinstance(p_obj, dict):
                    errors.append(f"[{sid}] {pfile.name} root must be a JSON object")
                    continue
                if p_obj.get("site_id") != sid:
                    errors.append(f"[{sid}] {pfile.name} site_id={p_obj.get('site_id')!r} != {sid!r}")
                if p_obj.get("domain") != dom:
                    errors.append(f"[{sid}] {pfile.name} domain={p_obj.get('domain')!r} != {dom!r}")
                dom_pois = p_obj.get("pois")
                if not isinstance(dom_pois, list):
                    errors.append(f"[{sid}] {pfile.name} 'pois' must be a list")
                    continue
                if p_obj.get("count") != len(dom_pois):
                    errors.append(
                        f"[{sid}] {pfile.name} count={p_obj.get('count')!r} != len(pois)={len(dom_pois)}"
                    )

                if num_edges > 0:
                    p_errs, unrest_count = _validate_poi_records(
                        sid,
                        dom_pois,
                        num_edges,
                        seen_poi_ids,
                        v3_domain=dom,
                        max_poi_snap_m=max_poi_snap_m,
                    )
                    errors.extend(p_errs)
                else:
                    unrest_count = sum(1 for p in dom_pois if isinstance(p, dict) and not p.get("rest"))

                total_pois += len(dom_pois)

                if dom == "food" and unrest_count != row.get("total_pool_pois"):
                    errors.append(
                        f"[{sid}] food unrestricted POI count ({unrest_count}) != index total_pool_pois ({row.get('total_pool_pois')})"
                    )
                if isinstance(dom_cb.get(dom), list) and len(dom_cb[dom]) == 26:
                    if _is_nonneg_int(dom_cb[dom][25]) and unrest_count < dom_cb[dom][25]:
                        errors.append(
                            f"[{sid}] {dom} unrestricted POI count ({unrest_count}) < "
                            f"domain_curves_border[{dom!r}][25] ({dom_cb[dom][25]})"
                        )
                if isinstance(dom_cp.get(dom), list) and len(dom_cp[dom]) == 26:
                    if _is_nonneg_int(dom_cp[dom][25]) and unrest_count < dom_cp[dom][25]:
                        errors.append(
                            f"[{sid}] {dom} unrestricted POI count ({unrest_count}) < "
                            f"domain_curves_point[{dom!r}][25] ({dom_cp[dom][25]})"
                        )
                if (
                    p0_inside_b0
                    and isinstance(dom_10m.get(dom), list)
                    and len(dom_10m[dom]) == 2
                    and _is_nonneg_int(dom_10m[dom][0])
                    and _is_nonneg_int(dom_10m[dom][1])
                    and dom_10m[dom][0] < dom_10m[dom][1]
                ):
                    errors.append(
                        f"[{sid}] domain_10m[{dom!r}] border ({dom_10m[dom][0]}) < point ({dom_10m[dom][1]}) "
                        f"while point_presets[0] lies inside border_origins[0]"
                    )

            if mt_types is not None:
                site_types = mt_types.get(sid)
                if not isinstance(site_types, dict):
                    errors.append(f"[{sid}] missing site entry in metrics_types.json")
                else:
                    errors.extend(
                        validate_site_metrics(
                            sid,
                            mg_groups.get(sid) if mg_groups is not None else None,
                            site_types,
                            group_codes,
                            index_row=row,
                        )
                    )

            sites_checked += 1

        if sites_checked == 0 and sites:
            errors.append(f"No site bundles checked in {sites_dir}")

        return ValidationReport(
            ok=(len(errors) == 0),
            errors=errors,
            sites_checked=sites_checked,
            total_pois=total_pois,
            total_nodes=total_nodes,
            total_edges=total_edges,
        )

    # schema_version == "2.1" (or fallback)
    for row in sites:
        if not isinstance(row, dict) or "id" not in row:
            continue
        sid = str(row["id"])
        sfile = sites_dir / f"{sid}.json"
        if not sfile.exists():
            if allow_subset:
                continue
            errors.append(f"[{sid}] missing site bundle file {sfile}")
            continue
        try:
            raw_bytes = sfile.read_bytes()
            if b"\r\n" in raw_bytes:
                errors.append(f"[{sid}] site bundle {sfile.name} contains CRLF line endings instead of canonical LF")
            actual_hash = hashlib.md5(raw_bytes).hexdigest()[:8]
            if "hash" in row and row["hash"] != actual_hash:
                errors.append(f"[{sid}] index hash={row['hash']!r} != actual bundle md5[:8]={actual_hash!r}")
            site_obj = json.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"[{sid}] failed to parse {sfile}: {exc}")
            continue

        site_errs = validate_site_bundle(
            site_obj,
            index_row=row,
            max_preset_snap_m=max_preset_snap_m,
            max_poi_snap_m=None if allow_subset else max_poi_snap_m,
        )
        errors.extend(site_errs)
        sites_checked += 1
        total_pois += len(site_obj.get("pois") or [])
        total_nodes += len(site_obj.get("nodes") or [])
        total_edges += len(site_obj.get("edges") or [])

    if allow_subset and sites_checked == 0 and sites:
        errors.append(f"No site bundle files found in {sites_dir} (allow_subset=True requires >= 1 site bundle)")

    return ValidationReport(
        ok=(len(errors) == 0),
        errors=errors,
        sites_checked=sites_checked,
        total_pois=total_pois,
        total_nodes=total_nodes,
        total_edges=total_edges,
    )
