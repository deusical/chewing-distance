"""Idempotent master merger for Wave-1 + Wave-2 campus bundles (v2.1) and split multi-domain v3.0 releases."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    import orjson

    def _dump_json_compact(obj: Any) -> bytes:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS)

    def _dump_json_indent2(obj: Any) -> bytes:
        return orjson.dumps(obj, option=orjson.OPT_INDENT_2) + b"\n"

    def _load_json_bytes(data: bytes | str) -> Any:
        return orjson.loads(data)

except ImportError:

    def _dump_json_compact(obj: Any) -> bytes:
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def _dump_json_indent2(obj: Any) -> bytes:
        return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    def _load_json_bytes(data: bytes | str) -> Any:
        if isinstance(data, bytes):
            return json.loads(data.decode("utf-8"))
        return json.loads(data)

from .conflation import chain_brand_key, conflate_campus_pois
from .constants import EXPORT_WALK_RADIUS_M, MAX_POI_SNAP_M, TAXONOMY_DOMAINS
from .geo import dist_to_rings_m, haversine_m
from .graph import WALK_SPEED_MPS, FastGraphSnapper
from .sites import manifest_file_kinds
from .taxonomy import (
    DEFAULT_TAXONOMY_PATH,
    _classify_food_signal,
    _classify_member_dict,
    code_to_legacy_cat,
    get_type_by_code,
    load_taxonomy_manifest,
    parse_lens_query,
)

PACKAGE_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = PACKAGE_DIR.parent
PROJECT_ROOT = PIPELINE_DIR.parent

DEFAULT_DATA_DIR = PROJECT_ROOT / "web" / "public" / "data"
DEFAULT_DATA_OUT_DIR = PIPELINE_DIR / "data_out"
DEFAULT_MANIFESTS_DIR = PIPELINE_DIR / "manifests"
DEFAULT_MANIFEST_ALL_PATH = DEFAULT_MANIFESTS_DIR / "sites_manifest_all.json"
DEFAULT_BATCHES_WAVE2_DIR = PIPELINE_DIR / "batches_wave2"

CROW_FLIES_10MIN_M = 810.0  # 10 min * 60 s/min * 1.35 m/s
WALK_METERS_PER_MIN = WALK_SPEED_MPS * 60.0  # 81.0 m/min
GRAD_ONLY_SITES = frozenset({"ucsf"})
CURATED_SITES = frozenset({"uc_berkeley", "mills_hs"})

_DEFAULT_DOMAIN_FALLBACK_CODE: Mapping[str, int] = {
    "food": 101,
    "grocery": 201,
    "health": 301,
    "transit": 411,
    "third_places": 510,
    "fitness": 601,
    "essentials": 705,
}


def _is_valid_raw_wave2_site(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    nodes = entry.get("nodes") or []
    edges = entry.get("edges") or []
    presets = entry.get("point_presets") or []
    borders = entry.get("border_origins") or []
    if not nodes or not edges or not presets or not borders:
        return False
    seeds = borders[0].get("seeds") or []
    return len(seeds) > 0


def _load_json_dict_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def compute_site_index_row(
    site_obj: dict[str, Any],
    meta: dict[str, Any] | None = None,
    snapper: FastGraphSnapper | None = None,
    site_bytes: bytes | None = None,
    b_times: list[float] | None = None,
    p_times: list[float] | None = None,
) -> dict[str, Any]:
    """
    Compute the national `index.json` v2.1 summary row (including 0..25 min curves,
    per-1k enrollment rates, independent share, unique brands, valid-until horizon,
    canonical MD5 bundle hash, and 810m crow-flies Barrier Tax) for a single campus bundle.
    """
    m = meta or {}
    sid = str(m.get("id") or site_obj["id"])
    if snapper is None and (b_times is None or p_times is None):
        snapper = FastGraphSnapper(site_obj["nodes"], site_obj["edges"])

    unrest = [p for p in site_obj.get("pois", []) if not p.get("rest")]
    b0 = site_obj["border_origins"][0]
    p0 = site_obj["point_presets"][0]

    if b_times is None:
        assert snapper is not None
        b_times = snapper.eval_times_min(
            b0["seeds"],
            unrest,
            set(b0.get("interior_edges") or []),
        )
    if p_times is None:
        assert snapper is not None
        p_times = snapper.eval_times_min(p0["snap"]["seeds"], unrest, None)

    p_crow_810 = sum(
        1 for u in unrest if haversine_m(float(p0["lat"]), float(p0["lon"]), float(u["lat"]), float(u["lon"])) <= CROW_FLIES_10MIN_M
    )
    b_crow_810 = sum(
        1 for u in unrest if dist_to_rings_m(float(u["lat"]), float(u["lon"]), b0["rings"]) <= CROW_FLIES_10MIN_M
    )

    b10_all = [u for u, t in zip(unrest, b_times) if t <= 10.0]
    p10_all = [u for u, t in zip(unrest, p_times) if t <= 10.0]

    b10_broad = len(b10_all)
    b10_strict = sum(1 for u in b10_all if u["cat"] == "strict")
    p10_broad = len(p10_all)
    p10_strict = sum(1 for u in p10_all if u["cat"] == "strict")

    indie_count_10m = sum(1 for u in b10_all if not u.get("ch"))
    chain_brands_10m = {chain_brand_key(u["name"]) for u in b10_all if u.get("ch")}
    unique_brands_10m = len(chain_brands_10m) + indie_count_10m

    indie_pct = (
        round(100.0 * indie_count_10m / b10_broad, 1)
        if b10_broad > 0
        else 0.0
    )

    center = site_obj.get("center") or [p0["lat"], p0["lon"]]
    lat = float(m["lat"] if "lat" in m else center[0])
    lon = float(m["lon"] if "lon" in m else center[1])

    c_lat, c_lon = float(center[0]), float(center[1])
    radius_m = float(site_obj.get("radius_m", 2400.0))
    max_border_dist_from_center_m = max(
        (
            haversine_m(c_lat, c_lon, float(pt[0]), float(pt[1]))
            for ring in b0["rings"]
            for pt in ring
        ),
        default=0.0,
    )
    valid_until_min = max(0, min(25, int((radius_m - max_border_dist_from_center_m) // WALK_METERS_PER_MIN)))

    if site_bytes is None:
        site_bytes = json.dumps(site_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    site_hash = hashlib.md5(site_bytes).hexdigest()[:8]

    has_explicit_null_ug = (
        sid in GRAD_ONLY_SITES
        or ("ug_enrollment" in m and m["ug_enrollment"] is None)
        or ("ug_enrollment" not in m and "ug_enrollment" in site_obj and site_obj["ug_enrollment"] is None)
    )
    control = str(m.get("control") or site_obj.get("control") or "")
    ug_enrollment: int | None
    ug_enrollment = None if has_explicit_null_ug else int(m.get("ug_enrollment") or site_obj.get("ug_enrollment") or 0)
    if ug_enrollment is None or ug_enrollment <= 0:
        ug_enrollment = None  # no denominator: per-1k rates are not defined
        border_10m_per_1k = None
        point_10m_per_1k = None
    else:
        border_10m_per_1k = round(b10_broad * 1000.0 / ug_enrollment, 1)
        point_10m_per_1k = round(p10_broad * 1000.0 / ug_enrollment, 1)

    return {
        "id": sid,
        "name": m.get("name") or site_obj.get("name", sid),
        "short_name": m.get("short_name") or site_obj.get("short_name") or site_obj.get("name", sid),
        "city": m.get("city") or site_obj.get("city", ""),
        "state": m.get("state") or site_obj.get("state", ""),
        "lat": lat,
        "lon": lon,
        "group": m.get("group") or site_obj.get("group", ""),
        "usnews_rank": m.get("usnews_rank") if "usnews_rank" in m else site_obj.get("usnews_rank"),
        "primary_border_label": b0["label"],
        "primary_point_label": p0["label"],
        "border_5m_broad": sum(1 for t in b_times if t <= 5.0),
        "border_10m_broad": b10_broad,
        "border_10m_strict": b10_strict,
        "border_15m_broad": sum(1 for t in b_times if t <= 15.0),
        "point_5m_broad": sum(1 for t in p_times if t <= 5.0),
        "point_10m_broad": p10_broad,
        "point_10m_strict": p10_strict,
        "point_15m_broad": sum(1 for t in p_times if t <= 15.0),
        "border_crow810_broad": b_crow_810,
        "point_crow810_broad": p_crow_810,
        "border_barrier_lost": max(0, b_crow_810 - b10_broad),
        "point_barrier_lost": max(0, p_crow_810 - p10_broad),
        "indie_pct_10m": indie_pct,
        "unique_brands_10m": unique_brands_10m,
        "valid_until_min": valid_until_min,
        "total_pool_pois": len(unrest),
        "curve_border_broad_0_25": [sum(1 for t in b_times if t <= minute) for minute in range(0, 26)],
        "curve_point_broad_0_25": [sum(1 for t in p_times if t <= minute) for minute in range(0, 26)],
        "curve_border_strict_0_25": [
            sum(1 for u, t in zip(unrest, b_times) if u["cat"] == "strict" and t <= minute)
            for minute in range(0, 26)
        ],
        "curve_point_strict_0_25": [
            sum(1 for u, t in zip(unrest, p_times) if u["cat"] == "strict" and t <= minute)
            for minute in range(0, 26)
        ],
        "ug_enrollment": ug_enrollment,
        "control": control,
        "border_10m_per_1k": border_10m_per_1k,
        "point_10m_per_1k": point_10m_per_1k,
        "hash": site_hash,
    }


def merge_all_sites(
    output_data_dir: Path | str = DEFAULT_DATA_DIR,
    manifest_path: Path | str = DEFAULT_MANIFEST_ALL_PATH,
    batches_wave2_dir: Path | str = DEFAULT_BATCHES_WAVE2_DIR,
    existing_sites_dir: Path | str | None = None,
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """
    Idempotently merge already-exported campus bundles and newly completed Wave-2
    shards into `output_data_dir / "sites"` and write `output_data_dir / "index.json"`
    (`schema_version: "2.1"`).

    Existing site files in `output_data_dir / "sites"` are preserved untouched unless
    `overwrite_existing=True`.
    """
    out_dir = Path(output_data_dir)
    out_sites_dir = out_dir / "sites"
    out_sites_dir.mkdir(parents=True, exist_ok=True)

    manifest_file = Path(manifest_path)
    manifest_rows: list[dict[str, Any]] = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest_by_id = {str(r["id"]): r for r in manifest_rows}

    w2_dir = Path(batches_wave2_dir)
    osm_w2_sites: dict[str, dict[str, Any]] = {}
    if w2_dir.exists():
        for shard_file in sorted(w2_dir.glob("osm_w2_*.json")):
            shard_data = _load_json_dict_safe(shard_file)
            for sid, raw_entry in shard_data.items():
                if _is_valid_raw_wave2_site(raw_entry):
                    osm_w2_sites[sid] = raw_entry

    ov_wave2 = _load_json_dict_safe(w2_dir / "overture_wave2.json")
    fsq_atp_wave2 = _load_json_dict_safe(w2_dir / "fsq_atp_wave2.json")
    fsq_wave2 = fsq_atp_wave2.get("foursquare", {}) if isinstance(fsq_atp_wave2, dict) else {}
    atp_wave2 = fsq_atp_wave2.get("alltheplaces", {}) if isinstance(fsq_atp_wave2, dict) else {}

    fallback_sites_dir = Path(existing_sites_dir) if existing_sites_dir is not None else None

    index_rows: list[dict[str, Any]] = []

    for sid, meta in manifest_by_id.items():
        site_path = out_sites_dir / f"{sid}.json"
        site_obj: dict[str, Any] | None = None
        site_bytes: bytes | None = None

        if site_path.exists() and not overwrite_existing:
            raw_bytes = site_path.read_bytes()
            if b"\r\n" in raw_bytes:
                raw_bytes = raw_bytes.replace(b"\r\n", b"\n")
                site_path.write_text(raw_bytes.decode("utf-8"), encoding="utf-8", newline="\n")
            site_bytes = raw_bytes
            site_obj = json.loads(raw_bytes.decode("utf-8"))
        elif (
            fallback_sites_dir is not None
            and (fallback_sites_dir / f"{sid}.json").exists()
            and not overwrite_existing
        ):
            site_obj = json.loads((fallback_sites_dir / f"{sid}.json").read_text(encoding="utf-8"))
            site_text = json.dumps(site_obj, separators=(",", ":"), ensure_ascii=False)
            site_path.write_text(site_text, encoding="utf-8", newline="\n")
            site_bytes = site_text.encode("utf-8")
        elif sid in osm_w2_sites:
            raw_site = osm_w2_sites[sid]
            snapper = FastGraphSnapper(raw_site["nodes"], raw_site["edges"])
            pois = conflate_campus_pois(
                site_id=sid,
                center_lat=float(meta["lat"]),
                center_lon=float(meta["lon"]),
                radius_m=float(raw_site.get("radius_m", 2400.0)),
                osm_list=raw_site.get("osm_pois") or [],
                ov_list=ov_wave2.get(sid) or [],
                fsq_list=fsq_wave2.get(sid) or [],
                atp_list=atp_wave2.get(sid) or [],
                snapper=snapper,
            )
            site_obj = {k: v for k, v in raw_site.items() if k != "osm_pois"}
            site_obj.setdefault("ug_enrollment", meta.get("ug_enrollment"))
            site_obj.setdefault("control", meta.get("control"))
            site_obj["pois"] = pois
            site_text = json.dumps(site_obj, separators=(",", ":"), ensure_ascii=False)
            site_path.write_text(site_text, encoding="utf-8", newline="\n")
            site_bytes = site_text.encode("utf-8")
            index_rows.append(compute_site_index_row(site_obj, meta, snapper=snapper, site_bytes=site_bytes))
            continue

        if site_obj is not None:
            snapper = FastGraphSnapper(site_obj["nodes"], site_obj["edges"])
            index_rows.append(compute_site_index_row(site_obj, meta, snapper=snapper, site_bytes=site_bytes))

    index_rows.sort(key=lambda r: (-r["border_10m_broad"], -r["point_10m_broad"]))
    payload = {
        "schema_version": "2.1",
        "count": len(index_rows),
        "walk_speed_mps": WALK_SPEED_MPS,
        "sites": index_rows,
    }
    (out_dir / "index.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return payload


METRICS_SCHEMA_VERSION = "3.1"
METRICS_COUNTING = "primary_type"
LUNCH_MAX_MIN = 12.5


def _count_types_primary(
    timed_pois: Sequence[tuple[Mapping[str, Any], float, float]],
) -> dict[str, list[int]]:
    """
    Count unrestricted timed POIs under their PRIMARY type `t` only.

    Returns a sparse `{"<code>": [border_10m, point_10m, border_15m, lunch]}` map (all-zero entries
    omitted, keys sorted). `lunch` is the border count within `LUNCH_MAX_MIN` (12.5) minutes. POIs are
    eligible when reachable within 15 min of the border or 10 min of the point preset.
    """
    acc: dict[int, list[int]] = {}
    for p, tb, tp in timed_pois:
        if not (tb <= 15.0 or tp <= 10.0):
            continue
        cell = acc.setdefault(int(p["t"]), [0, 0, 0, 0])
        if tb <= 10.0:
            cell[0] += 1
        if tp <= 10.0:
            cell[1] += 1
        if tb <= 15.0:
            cell[2] += 1
        if tb <= LUNCH_MAX_MIN:
            cell[3] += 1
    return {str(code): cell for code, cell in sorted(acc.items()) if any(cell)}


def _sum_types_into_groups(
    type_counts: Mapping[str, Sequence[int]],
    group_lenses: Sequence[tuple[str, frozenset[int]]],
) -> dict[str, list[int]]:
    """Dense per-group `[b10, p10, b15, lunch]` as the exact sum of the group's primary-type counts."""
    out: dict[str, list[int]] = {}
    for gp, codes in group_lenses:
        tot = [0, 0, 0, 0]
        for code in codes:
            cell = type_counts.get(str(code))
            if cell:
                for i in range(4):
                    tot[i] += int(cell[i])
        out[gp] = tot
    return out


def _poi_time_min_from_dijkstra(
    bt: Sequence[float],
    edges: Sequence[Sequence[Any]],
    poi: Mapping[str, Any],
    interior_set: set[int] | None = None,
) -> float:
    eidx = int(poi["e"])
    sd = float(poi["sd"])
    if interior_set and eidx in interior_set:
        return (sd / WALK_SPEED_MPS) / 60.0
    edge = edges[eidx]
    u, v, tot_t = int(edge[0]), int(edge[1]), float(edge[3])
    frac = float(poi["f"])
    t_s = min(bt[u] + frac * tot_t, bt[v] + (1.0 - frac) * tot_t) + sd / WALK_SPEED_MPS
    return t_s / 60.0


def _load_split_site_dir(site_dir: Path) -> tuple[dict[str, Any] | None, dict[str, list[dict[str, Any]]]]:
    graph_file = site_dir / "graph.json"
    if not graph_file.is_file():
        return None, {}
    graph_obj = json.loads(graph_file.read_text(encoding="utf-8"))
    dom_pois: dict[str, list[dict[str, Any]]] = {}
    for dom in TAXONOMY_DOMAINS:
        pfile = site_dir / f"pois.{dom}.json"
        if pfile.is_file():
            p_obj = json.loads(pfile.read_text(encoding="utf-8"))
            if isinstance(p_obj, dict) and isinstance(p_obj.get("pois"), list):
                dom_pois[dom] = list(p_obj["pois"])
    return graph_obj, dom_pois


def _assemble_site_domain_pois(
    sid: str,
    site_obj: Mapping[str, Any],
    snapper: FastGraphSnapper,
    explicit_dom_pois: Mapping[str, Sequence[dict[str, Any]]] | None,
    existing_split_pois: Mapping[str, Sequence[dict[str, Any]]] | None = None,
    *,
    max_snap_m: float | None = MAX_POI_SNAP_M,
) -> dict[str, list[dict[str, Any]]]:
    raw_by_dom: dict[str, list[dict[str, Any]]] = {dom: [] for dom in TAXONOMY_DOMAINS}

    if explicit_dom_pois is not None:
        for dom, plist in explicit_dom_pois.items():
            if dom not in TAXONOMY_DOMAINS:
                raise ValueError(f"[{sid}] unknown taxonomy domain {dom!r}")
            raw_by_dom[dom] = [dict(p) for p in plist]
        if "food" not in explicit_dom_pois:
            if isinstance(site_obj.get("domain_pois"), Mapping) and "food" in site_obj["domain_pois"]:
                raw_by_dom["food"] = [dict(p) for p in site_obj["domain_pois"]["food"]]
            elif existing_split_pois and "food" in existing_split_pois:
                raw_by_dom["food"] = [dict(p) for p in existing_split_pois["food"]]
            elif isinstance(site_obj.get("pois"), list):
                for rp in site_obj["pois"]:
                    p_copy = dict(rp)
                    rt = p_copy.get("t")
                    tt = get_type_by_code(rt) if (isinstance(rt, int) and not isinstance(rt, bool)) else None
                    if (tt is None and p_copy.get("domain", "food") == "food") or (
                        tt is not None and tt.domain == "food"
                    ):
                        raw_by_dom["food"].append(p_copy)
    elif isinstance(site_obj.get("domain_pois"), Mapping):
        for dom, plist in site_obj["domain_pois"].items():
            if dom not in TAXONOMY_DOMAINS:
                raise ValueError(f"[{sid}] unknown taxonomy domain {dom!r}")
            raw_by_dom[dom] = [dict(p) for p in plist]
    elif existing_split_pois:
        for dom, plist in existing_split_pois.items():
            if dom in TAXONOMY_DOMAINS:
                raw_by_dom[dom] = [dict(p) for p in plist]
    else:
        for rp in site_obj.get("pois") or []:
            p_copy = dict(rp)
            rt = p_copy.get("t")
            tt = get_type_by_code(rt) if (isinstance(rt, int) and not isinstance(rt, bool)) else None
            if tt is not None:
                raw_by_dom[tt.domain].append(p_copy)
            elif p_copy.get("domain") in TAXONOMY_DOMAINS:
                raw_by_dom[str(p_copy["domain"])].append(p_copy)
            else:
                raw_by_dom["food"].append(p_copy)

    out_by_dom: dict[str, list[dict[str, Any]]] = {dom: [] for dom in TAXONOMY_DOMAINS}
    for dom in TAXONOMY_DOMAINS:
        for p in raw_by_dom[dom]:
            rt = p.get("t")
            tt = get_type_by_code(rt) if (isinstance(rt, int) and not isinstance(rt, bool)) else None
            if tt is None or tt.domain != dom:
                if dom == "food":
                    sig = f"{p.get('tag') or ''} {p.get('cuisine') or ''}".strip()
                    match = _classify_food_signal(
                        sig,
                        str(p.get("name") or ""),
                        is_meal_hint=(p.get("cat") == "strict"),
                    )
                    p["t"] = match.code
                    if match.secondary_code is not None and p.get("t2") is None:
                        p["t2"] = match.secondary_code
                else:
                    m_any = _classify_member_dict(p)
                    if m_any is not None and m_any.domain == dom:
                        p["t"] = m_any.code
                        if m_any.secondary_code is not None and p.get("t2") is None:
                            p["t2"] = m_any.secondary_code
                    else:
                        p["t"] = _DEFAULT_DOMAIN_FALLBACK_CODE[dom]
            else:
                p["t"] = int(rt)

            if "t2" in p:
                rt2 = p["t2"]
                if rt2 is None:
                    p.pop("t2", None)
                elif (
                    isinstance(rt2, int)
                    and not isinstance(rt2, bool)
                    and get_type_by_code(rt2) is not None
                    and rt2 != p["t"]
                ):
                    p["t2"] = int(rt2)
                else:
                    p.pop("t2", None)

            p["domain"] = dom
            if dom == "food":
                p["cat"] = code_to_legacy_cat(int(p["t"])) or (
                    p["cat"] if p.get("cat") in ("strict", "broad") else "broad"
                )
            elif p.get("cat") not in ("strict", "broad", *TAXONOMY_DOMAINS):
                p["cat"] = "broad"

            if "e" not in p or "f" not in p or "sd" not in p:
                e_idx, frac, snap_d = snapper.snap(float(p["lat"]), float(p["lon"]))
                p.setdefault("e", e_idx)
                p.setdefault("f", frac)
                p.setdefault("sd", snap_d)

            if max_snap_m is not None and float(p.get("sd", 0.0)) > max_snap_m:
                continue

            out_by_dom[dom].append(p)

    return out_by_dom


def _process_single_site_split_release(args: tuple[Any, ...]) -> tuple[str, dict[str, Any], dict[str, list[int]], dict[str, list[int]]]:
    (
        sid,
        site_obj,
        existing_split_pois,
        meta,
        collection,
        collections_list,
        conference,
        tags,
        out_sites_dir_str,
        explicit_for_site,
        group_lenses,
    ) = args
    out_sites_dir = Path(out_sites_dir_str)
    nodes = site_obj["nodes"]
    edges = site_obj["edges"]
    p0 = site_obj["point_presets"][0]
    b0 = site_obj["border_origins"][0]

    city = str(meta.get("city") or site_obj.get("city") or "")
    state = str(meta.get("state") or site_obj.get("state") or "")
    subtitle = str(
        site_obj.get("subtitle")
        or meta.get("subtitle")
        or (f"{city}, {state}" if city and state else (city or state))
    )
    center = site_obj.get("center") or (
        [float(meta["lat"]), float(meta["lon"])]
        if ("lat" in meta and "lon" in meta)
        else [float(p0["lat"]), float(p0["lon"])]
    )

    has_explicit_null_ug = (
        sid in GRAD_ONLY_SITES
        or ("ug_enrollment" in meta and meta["ug_enrollment"] is None)
        or (
            "ug_enrollment" not in meta
            and "ug_enrollment" in site_obj
            and site_obj["ug_enrollment"] is None
        )
    )
    ug_val: int | None = (
        None
        if has_explicit_null_ug
        else int(
            meta.get("ug_enrollment")
            or site_obj.get("ug_enrollment")
            or meta.get("enrollment")
            or site_obj.get("enrollment")
            or 0
        )
    )
    if ug_val is not None and ug_val <= 0:
        ug_val = None  # no denominator: per-1k rates are not defined
    if ug_val is not None and "ug_enrollment" not in meta:
        meta["ug_enrollment"] = ug_val

    graph_obj: dict[str, Any] = {
        "id": sid,
        "name": str(meta.get("name") or site_obj.get("name") or sid),
        "short_name": str(
            meta.get("short_name")
            or site_obj.get("short_name")
            or meta.get("name")
            or site_obj.get("name")
            or sid
        ),
        "subtitle": subtitle,
        "city": city,
        "state": state,
        "collection": collection,
        "group": str(meta.get("group") or site_obj.get("group") or ""),
        "usnews_rank": meta["usnews_rank"] if "usnews_rank" in meta else site_obj.get("usnews_rank"),
        "ug_enrollment": ug_val,
        "control": str(meta.get("control") or site_obj.get("control") or ""),
        "center": center,
        "default_zoom": int(site_obj.get("default_zoom", 15)),
        "radius_m": float(site_obj.get("radius_m", EXPORT_WALK_RADIUS_M)),
        "stats": site_obj.get("stats")
        or {
            "raw_nodes": len(nodes),
            "compressed_nodes": len(nodes),
            "compressed_edges": len(edges),
        },
        "point_presets": site_obj["point_presets"],
        "border_origins": site_obj["border_origins"],
        "context_polygons": site_obj.get("context_polygons") or [],
        "context_lines": site_obj.get("context_lines") or [],
        "nodes": nodes,
        "edges": edges,
    }
    if meta.get("attributes"):
        graph_obj["attributes"] = meta["attributes"]

    site_out_dir = out_sites_dir / sid
    site_out_dir.mkdir(parents=True, exist_ok=True)

    graph_bytes = json.dumps(graph_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    (site_out_dir / "graph.json").write_bytes(graph_bytes)
    graph_hash = hashlib.md5(graph_bytes).hexdigest()[:8]

    snapper = FastGraphSnapper(nodes, edges)
    by_domain = _assemble_site_domain_pois(
        sid=sid,
        site_obj=site_obj,
        snapper=snapper,
        explicit_dom_pois=explicit_for_site,
        existing_split_pois=existing_split_pois,
    )

    poi_hashes: dict[str, str] = {}
    for dom in TAXONOMY_DOMAINS:
        dom_pois = by_domain[dom]
        should_write = dom == "food" or len(dom_pois) > 0
        p_path = site_out_dir / f"pois.{dom}.json"
        if should_write:
            pois_payload = {
                "site_id": sid,
                "domain": dom,
                "count": len(dom_pois),
                "pois": dom_pois,
            }
            pois_bytes = _dump_json_compact(pois_payload)
            p_path.write_bytes(pois_bytes)
            poi_hashes[dom] = hashlib.md5(pois_bytes).hexdigest()[:8]
        elif p_path.is_file():
            p_path.unlink()

    # Run multi-source Dijkstra once for border and once for point across all domains
    interior_set = set(b0.get("interior_edges") or [])
    bt_border = snapper.dijkstra(b0["seeds"])
    bt_point = snapper.dijkstra(p0["snap"]["seeds"])

    all_unrest_timed: list[tuple[dict[str, Any], float, float]] = []
    domain_curves_border: dict[str, list[int]] = {}
    domain_curves_point: dict[str, list[int]] = {}
    domain_10m: dict[str, list[int]] = {}
    food_b_times: list[float] | None = None
    food_p_times: list[float] | None = None

    for dom in TAXONOMY_DOMAINS:
        if dom in poi_hashes:
            dom_unrest = [p for p in by_domain[dom] if not p.get("rest")]
            dom_b_times = [
                _poi_time_min_from_dijkstra(bt_border, edges, p, interior_set) for p in dom_unrest
            ]
            dom_p_times = [
                _poi_time_min_from_dijkstra(bt_point, edges, p, None) for p in dom_unrest
            ]
            if dom == "food":
                food_b_times = dom_b_times
                food_p_times = dom_p_times
            for p, tb, tp in zip(dom_unrest, dom_b_times, dom_p_times):
                all_unrest_timed.append((p, tb, tp))
            cb = [sum(1 for t in dom_b_times if t <= minute) for minute in range(0, 26)]
            cp = [sum(1 for t in dom_p_times if t <= minute) for minute in range(0, 26)]
            domain_curves_border[dom] = cb
            domain_curves_point[dom] = cp
            domain_10m[dom] = [cb[10], cp[10]]
        else:
            domain_10m[dom] = [0, 0]

    # Primary-type counting: every POI is counted exactly once, under its primary `t` only
    # (secondary `t2` never adds to a count). Groups are exact sums of their types.
    site_type_counts = _count_types_primary(all_unrest_timed)
    site_group_counts = _sum_types_into_groups(site_type_counts, group_lenses)

    food_bundle = {**graph_obj, "pois": by_domain["food"]}
    row = compute_site_index_row(
        food_bundle,
        meta=meta,
        snapper=snapper,
        site_bytes=b"",
        b_times=food_b_times,
        p_times=food_p_times,
    )
    row["hash"] = hashlib.md5(
        f"{graph_hash}:{poi_hashes['food']}".encode("utf-8")
    ).hexdigest()[:8]
    row["collection"] = collection
    row["collections"] = collections_list
    row["conference"] = conference
    row["tags"] = tags
    row["graph_hash"] = graph_hash
    row["poi_hashes"] = poi_hashes
    row["domain_10m"] = domain_10m
    row["domain_curves_border"] = domain_curves_border
    row["domain_curves_point"] = domain_curves_point
    if meta.get("attributes"):
        row["attributes"] = meta["attributes"]

    return sid, row, site_group_counts, site_type_counts


def build_v3_split_release(
    data_dir: Path | str = DEFAULT_DATA_OUT_DIR,
    *,
    source_sites_dir: Path | str | None = None,
    manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR,
    manifest_path: Path | str | None = None,
    site_bundles: Mapping[str, dict[str, Any]] | None = None,
    domain_pois_by_site: Mapping[str, Mapping[str, Sequence[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """
    Build a v3.0 split multi-domain release into `data_dir`:
      - `<data_dir>/collections.json` and `<data_dir>/taxonomy.json` (canonical LF copies)
      - `<data_dir>/sites/<id>/graph.json` (pure walk graph + presets + borders, zero POIs)
      - `<data_dir>/sites/<id>/pois.<domain>.json` (per-domain POI payloads)
      - `<data_dir>/metrics_groups.json` (17 taxonomy groups, `[border_10m, point_10m, border_15m, lunch]`,
        primary-type counting: exact sums of their types)
      - `<data_dir>/metrics_types.json` (sparse per-leaf-type counts, same 4 horizons, primary `t` only)
      - `<data_dir>/index.json` (`schema_version: "3.0"`, multi-collection + multi-domain hashes & curves)
    """
    out_dir = Path(data_dir)
    out_sites_dir = out_dir / "sites"
    out_sites_dir.mkdir(parents=True, exist_ok=True)

    m_dir = Path(manifests_dir)
    collections_src = (
        m_dir / "collections.json"
        if (m_dir / "collections.json").is_file()
        else DEFAULT_MANIFESTS_DIR / "collections.json"
    )
    taxonomy_src = (
        m_dir / "taxonomy.json"
        if (m_dir / "taxonomy.json").is_file()
        else DEFAULT_TAXONOMY_PATH
    )
    conf_tags_src = (
        m_dir / "conference_tags.json"
        if (m_dir / "conference_tags.json").is_file()
        else DEFAULT_MANIFESTS_DIR / "conference_tags.json"
    )

    collections_bytes = collections_src.read_bytes().replace(b"\r\n", b"\n")
    if not collections_bytes.endswith(b"\n"):
        collections_bytes += b"\n"
    (out_dir / "collections.json").write_bytes(collections_bytes)
    collections_obj: dict[str, Any] = json.loads(collections_bytes.decode("utf-8"))

    taxonomy_bytes = taxonomy_src.read_bytes().replace(b"\r\n", b"\n")
    if not taxonomy_bytes.endswith(b"\n"):
        taxonomy_bytes += b"\n"
    (out_dir / "taxonomy.json").write_bytes(taxonomy_bytes)
    taxonomy_obj: dict[str, Any] = load_taxonomy_manifest(taxonomy_src)

    raw_conf_tags = _load_json_dict_safe(conf_tags_src)
    legacy_slug_map: dict[str, str] = {
        str(k): str(v) for k, v in (collections_obj.get("legacy_slug_map") or {}).items()
    }
    reverse_legacy_map: dict[str, str] = {v: k for k, v in legacy_slug_map.items()}

    def _canon_sid(raw_id: str) -> str:
        return legacy_slug_map.get(raw_id, raw_id)

    conf_tags: dict[str, dict[str, Any]] = {}
    for k, v in raw_conf_tags.items():
        if isinstance(v, dict):
            conf_tags[_canon_sid(str(k))] = v

    collections_for_site: dict[str, list[str]] = {}
    for col in collections_obj.get("collections") or []:
        col_id = str(col["id"])
        for raw_sid in col.get("site_ids") or []:
            csid = _canon_sid(str(raw_sid))
            bucket = collections_for_site.setdefault(csid, [])
            if col_id not in bucket:
                bucket.append(col_id)

    manifest_by_id: dict[str, dict[str, Any]] = {}
    if manifest_path is not None:
        m_rows: list[dict[str, Any]] = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        for row in m_rows:
            cid = _canon_sid(str(row["id"]))
            manifest_by_id[cid] = {**manifest_by_id.get(cid, {}), **row, "id": cid}
    else:
        for m_name in manifest_file_kinds(collections_obj):
            m_file = m_dir / m_name
            if not m_file.is_file():
                continue
            m_rows = json.loads(m_file.read_text(encoding="utf-8"))
            for row in m_rows:
                cid = _canon_sid(str(row["id"]))
                manifest_by_id[cid] = {**manifest_by_id.get(cid, {}), **row, "id": cid}

    # Discover sites to export
    discovered: list[tuple[str, dict[str, Any], dict[str, list[dict[str, Any]]]]] = []
    if site_bundles is not None:
        for raw_sid, bundle in site_bundles.items():
            sid = _canon_sid(str(raw_sid))
            discovered.append((sid, bundle, {}))
    else:
        src_dir = Path(source_sites_dir) if source_sites_dir is not None else (DEFAULT_DATA_DIR / "sites")
        candidate_ids: list[str] = list(manifest_by_id.keys())
        seen_cands = set(candidate_ids)

        if manifest_path is None:
            if src_dir.is_dir():
                for jf in sorted(src_dir.glob("*.json")):
                    if "." in jf.stem:
                        continue
                    cid = _canon_sid(jf.stem)
                    if cid not in seen_cands:
                        seen_cands.add(cid)
                        candidate_ids.append(cid)
                for sd in sorted(p for p in src_dir.iterdir() if p.is_dir()):
                    if "." in sd.name or not (sd / "graph.json").is_file():
                        continue
                    cid = _canon_sid(sd.name)
                    if cid not in seen_cands:
                        seen_cands.add(cid)
                        candidate_ids.append(cid)
            if out_sites_dir.is_dir():
                for sd in sorted(p for p in out_sites_dir.iterdir() if p.is_dir()):
                    if "." in sd.name or sd.name in legacy_slug_map or not (sd / "graph.json").is_file():
                        continue
                    cid = _canon_sid(sd.name)
                    if cid not in seen_cands:
                        seen_cands.add(cid)
                        candidate_ids.append(cid)

        for sid in candidate_ids:
            leg_sid = reverse_legacy_map.get(sid)
            mono_path = src_dir / f"{sid}.json"
            leg_mono_path = (src_dir / f"{leg_sid}.json") if leg_sid else None
            if source_sites_dir is None and (out_sites_dir / sid / "graph.json").is_file():
                g_obj, split_pois = _load_split_site_dir(out_sites_dir / sid)
                if g_obj is not None:
                    discovered.append((sid, g_obj, split_pois))
            elif mono_path.is_file():
                s_obj = json.loads(mono_path.read_text(encoding="utf-8"))
                discovered.append((sid, s_obj, {}))
            elif leg_mono_path is not None and leg_mono_path.is_file():
                s_obj = json.loads(leg_mono_path.read_text(encoding="utf-8"))
                s_obj["id"] = sid
                discovered.append((sid, s_obj, {}))
            elif (src_dir / sid / "graph.json").is_file():
                g_obj, split_pois = _load_split_site_dir(src_dir / sid)
                if g_obj is not None:
                    discovered.append((sid, g_obj, split_pois))
            elif (out_sites_dir / sid / "graph.json").is_file():
                g_obj, split_pois = _load_split_site_dir(out_sites_dir / sid)
                if g_obj is not None:
                    discovered.append((sid, g_obj, split_pois))

    group_paths: list[str] = [
        str(grp["path"])
        for dom_entry in taxonomy_obj.get("domains") or []
        for grp in dom_entry.get("groups") or []
    ]
    group_lenses: list[tuple[str, frozenset[int]]] = [
        (gp, parse_lens_query(gp)) for gp in group_paths
    ]

    tasks: list[tuple[Any, ...]] = []
    for sid, site_obj, existing_split_pois in discovered:
        meta = {**manifest_by_id.get(sid, {}), "id": sid}

        # Resolve collection, collections, conference, and tags
        known_cols = list(collections_for_site.get(sid) or [])
        explicit_col = meta.get("collection") or site_obj.get("collection")
        if explicit_col and (not known_cols or str(explicit_col) in known_cols):
            collection = str(explicit_col)
        elif known_cols:
            collection = known_cols[0]
        else:
            ctrl_hint = str(meta.get("control") or site_obj.get("control") or "")
            collection = "hs_bay_area" if ctrl_hint == "High School" else "universities"

        raw_cols = meta.get("collections") or site_obj.get("collections")
        if isinstance(raw_cols, list) and raw_cols:
            collections_list = [str(c) for c in raw_cols if c]
        elif known_cols:
            collections_list = known_cols
        else:
            collections_list = [collection]
        if collection not in collections_list:
            collections_list = [collection, *collections_list]

        ct_entry = conf_tags.get(sid) or {}
        if "conference" in meta and meta["conference"] is not None:
            conference: str | None = str(meta["conference"])
        elif "conference" in site_obj and site_obj["conference"] is not None:
            conference = str(site_obj["conference"])
        elif ct_entry.get("conference") is not None:
            conference = str(ct_entry["conference"])
        else:
            conference = None

        if isinstance(meta.get("tags"), list):
            tags = [str(t) for t in meta["tags"] if t]
        elif isinstance(site_obj.get("tags"), list):
            tags = [str(t) for t in site_obj["tags"] if t]
        elif isinstance(ct_entry.get("tags"), list):
            tags = [str(t) for t in ct_entry["tags"] if t]
        else:
            tags = []
            for hs_key in ("region_sub", "district"):
                val = meta.get(hs_key) or site_obj.get(hs_key)
                if val and str(val) not in tags:
                    tags.append(str(val))

        explicit_for_site = domain_pois_by_site.get(sid) if domain_pois_by_site is not None else None
        task_arg = (
            sid,
            site_obj,
            existing_split_pois,
            meta,
            collection,
            collections_list,
            conference,
            tags,
            str(out_sites_dir),
            explicit_for_site,
            group_lenses,
        )
        tasks.append(task_arg)

    index_rows: list[dict[str, Any]] = []
    raw_groups_by_site: dict[str, dict[str, list[int]]] = {}
    raw_types_by_site: dict[str, dict[str, list[int]]] = {}

    if len(tasks) <= 1:
        for t in tasks:
            sid, row, site_group_counts, site_type_counts = _process_single_site_split_release(t)
            index_rows.append(row)
            raw_groups_by_site[sid] = site_group_counts
            raw_types_by_site[sid] = site_type_counts
    else:
        max_workers = min(os.cpu_count() or 4, 12)
        with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as executor:
            for sid, row, site_group_counts, site_type_counts in executor.map(
                _process_single_site_split_release, tasks
            ):
                index_rows.append(row)
                raw_groups_by_site[sid] = site_group_counts
                raw_types_by_site[sid] = site_type_counts

    index_rows.sort(key=lambda r: (-r["border_10m_broad"], -r["point_10m_broad"], r["id"]))

    ordered_groups = {r["id"]: raw_groups_by_site[r["id"]] for r in index_rows}
    metrics_groups_payload = {
        "schema_version": METRICS_SCHEMA_VERSION,
        "counting": METRICS_COUNTING,
        "groups": ordered_groups,
    }
    (out_dir / "metrics_groups.json").write_bytes(
        _dump_json_compact(metrics_groups_payload) + b"\n"
    )

    ordered_types = {r["id"]: raw_types_by_site[r["id"]] for r in index_rows}
    metrics_types_payload = {
        "schema_version": METRICS_SCHEMA_VERSION,
        "counting": METRICS_COUNTING,
        "types": ordered_types,
    }
    (out_dir / "metrics_types.json").write_bytes(
        _dump_json_compact(metrics_types_payload) + b"\n"
    )

    index_payload = {
        "schema_version": "3.0",
        "count": len(index_rows),
        "walk_speed_mps": WALK_SPEED_MPS,
        "sites": index_rows,
    }
    (out_dir / "index.json").write_bytes(
        _dump_json_indent2(index_payload)
    )
    # Once enabled, keep the optional sidecar in step with subsequent builds.
    from .arrivals import FILENAME, write_arrivals

    if (out_dir / FILENAME).is_file():
        write_arrivals(out_dir)
    return index_payload
