"""Foursquare Open Source Places 5,000 m all-7-domains batch extractor.

Queries Source Cooperative GeoParquet shards using DuckDB httpfs, filters out closed/stale
venues, classifies via `chewing_distance.taxonomy.classify_foursquare`, and applies
domain-scoped former-tenant ghost suppression and duplicate collapse.
"""

from __future__ import annotations

import concurrent.futures
import logging
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import duckdb

from ..conflation import normalize_address, repair_mojibake
from ..constants import (
    DEFAULT_FSQ_RELEASE,
    DEFAULT_FSQ_SAMPLE_URL,
    DEFAULT_FSQ_SHARD_URL_TMPL,
    RAW_BBOX_PAD_M,
    RAW_FETCH_RADIUS_M,
)
from ..geo import bbox_around, haversine_m
from ..taxonomy import (
    TaxonomyMatch,
    classify_foursquare,
    ghost_suppression_scope_key,
)

logger = logging.getLogger(__name__)

# Non-public / non-walkability noise exclusions for Foursquare
_FSQ_BAD_LABEL_SUBSTRS: tuple[str, ...] = (
    "Corporate Cafeteria",
    "Corporate Coffee Shop",
    "Airport Lounge",
    "College Residence Hall",
    "Fraternity House",
    "Sorority House",
    "Food Bank",
    "Soup Kitchen",
    "Vending Machine",
    "Cooking School",
    "Wine Tour",
    "Distillery Tour",
)

_FSQ_NON_PUBLIC_NAME_RE = re.compile(
    r"("
    r"\bflight\s+kitchen\b"
    r"|\bemployee\s+caf[eé]\b"
    r"|\b(?:admirals\s+club|sky\s+club|united\s+club|centurion\s+lounge|maple\s+leaf\s+lounge|uso\s+lounge|priority\s+pass)\b"
    r"|\b(?:fraternity|sorority)\b"
    r"|^(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|omicron|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\s+"
    r"(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|omicron|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\b"
    r"|\b(?:residence\s+hall|dormitory|student\s+housing)\b"
    r"|\b(?:vending\s+machine|redbox|watermill\s+express|glacier\s+water|primo\s+water|coinstar|minutekey)\b"
    r")",
    re.I,
)

_CORPORATE_BADGE_RE = re.compile(
    r"\b(novartis|genentech|google|meta|apple|amazon|microsoft|salesforce|oracle|intel|cisco|"
    r"nvidia|biogen|amgen|pfizer|illumina|qualcomm|broadcom)\s+"
    r"(?:caf[eé]|cafeteria|dining|kitchen|microkitchen)\b",
    re.I,
)

_AIRPORT_LOUNGE_ADDR_RE = re.compile(
    r"\b(?:admirals\s+club|sky\s+club|united\s+club|centurion\s+lounge|employee)\b",
    re.I,
)

_CATERER_WORD_RE = re.compile(r"\bcater(?:ing|er|ers)\b", re.I)
_REAL_FOOD_VENUE_WORD_RE = re.compile(
    r"\b(restaurant|cafe|caff[eé]|coffee|bakery|deli|bistro|grill|kitchen|pizzeria|pizza|taco|taqueria|bbq|barbecue|diner|market)\b",
    re.I,
)

_NON_STOREFRONT_CODES = frozenset({130, 501, 502, 510, 511, 512, 604})


def ascii_fold(s: str | None) -> str:
    if not s:
        return ""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def normalize_name_collapsed(name: str | None) -> str:
    if not name:
        return ""
    s = ascii_fold(name).lower()
    s = re.sub(r"#\s*\d+", " ", s)
    s = re.sub(r"&", " and ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    s = repair_mojibake(str(val))
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _is_food_truck_or_stand(labels: list[str], name: str) -> bool:
    for lbl in labels:
        if "Food Truck" in lbl or "Food Stand" in lbl:
            return True
    return bool(re.search(r"\b(food\s+truck|taco\s+truck)\b", name, re.I))


def discover_fsq_shards(
    sites: dict[str, tuple[float, float]],
    sample_url: str = DEFAULT_FSQ_SAMPLE_URL,
    pad_deg: float = 1.25,
    bbox_pad_m: float = RAW_BBOX_PAD_M,
) -> dict[int, list[str]]:
    """Discover which FSQ shard parquet files intersect site bounding boxes."""
    con = duckdb.connect()
    try:
        con.execute("INSTALL httpfs; LOAD httpfs; SET threads=4;")
        df = con.execute(
            f"""
            SELECT CAST(file_id AS INT) AS fid,
                   MIN(latitude) AS min_lat, MAX(latitude) AS max_lat,
                   MIN(longitude) AS min_lon, MAX(longitude) AS max_lon
            FROM read_parquet('{sample_url}')
            GROUP BY fid
            ORDER BY fid
            """
        ).fetchdf()
    finally:
        con.close()

    shard_to_sites: dict[int, list[str]] = {}
    for _, row in df.iterrows():
        fid = int(row["fid"])
        s_min_lat = float(row["min_lat"]) - pad_deg
        s_max_lat = float(row["max_lat"]) + pad_deg
        s_min_lon = float(row["min_lon"]) - pad_deg
        s_max_lon = float(row["max_lon"]) + pad_deg
        matched: list[str] = []
        for sid, (clat, clon) in sites.items():
            south, west, north, east = bbox_around(clat, clon, bbox_pad_m)
            if s_min_lat <= north and s_max_lat >= south and s_min_lon <= east and s_max_lon >= west:
                matched.append(sid)
        if matched:
            shard_to_sites[fid] = matched

    return shard_to_sites


def _cluster_tight_bboxes(
    sids: list[str],
    sites: dict[str, tuple[float, float]],
    bbox_pad_m: float = RAW_BBOX_PAD_M,
) -> list[tuple[float, float, float, float]]:
    anchors: list[tuple[float, float, list[tuple[float, float, float, float]]]] = []
    for sid in sids:
        clat, clon = sites[sid]
        south, west, north, east = bbox_around(clat, clon, bbox_pad_m)
        box = (south, north, west, east)
        placed = False
        for _, (alat, alon, grp) in enumerate(anchors):
            if haversine_m(clat, clon, alat, alon) <= 1200.0:
                grp.append(box)
                placed = True
                break
        if not placed:
            anchors.append((clat, clon, [box]))

    out: list[tuple[float, float, float, float]] = []
    for _, _, grp in anchors:
        out.append(
            (
                min(b[0] for b in grp),
                max(b[1] for b in grp),
                min(b[2] for b in grp),
                max(b[3] for b in grp),
            )
        )
    return out


def _prepare_unique_fsq_tuple(tup: tuple[Any, ...]) -> dict[str, Any] | None:
    """Classify a single Foursquare row across all 7 domains and evaluate freshness."""
    (
        pid_raw,
        name_raw,
        lat_raw,
        lon_raw,
        addr_raw,
        locality_raw,
        region_raw,
        postcode_raw,
        d_created_raw,
        d_refreshed_raw,
        tel_raw,
        website_raw,
        cat_ids_raw,
        labels_raw,
    ) = tup

    d_created = str(d_created_raw or "").strip()
    d_refreshed = str(d_refreshed_raw or "").strip()

    addr = _clean_str(addr_raw) or None
    tel = _clean_str(tel_raw) or None
    website = _clean_str(website_raw) or None
    has_addr = bool(addr)
    has_tel_web = bool(tel or website)

    if d_created < "2023-01-01" and not has_addr and not has_tel_web and d_refreshed in ("2024-10-25", "2024-10-26"):
        return None
    if d_refreshed < "2023-01-01" and not (d_created >= "2022-01-01" and has_addr and has_tel_web):
        return None

    name = _clean_str(name_raw)
    if not name:
        return None

    labels = [_clean_str(x) for x in (labels_raw or ()) if _clean_str(x)]
    cat_ids = [str(x).strip() for x in (cat_ids_raw or ()) if str(x).strip()]

    if _FSQ_NON_PUBLIC_NAME_RE.search(name) or _CORPORATE_BADGE_RE.search(name):
        return None
    if addr and _AIRPORT_LOUNGE_ADDR_RE.search(addr):
        return None
    if any(bad in lbl for lbl in labels for bad in _FSQ_BAD_LABEL_SUBSTRS):
        return None
    if labels and all("Caterer" in lbl for lbl in labels):
        return None
    if _CATERER_WORD_RE.search(name) and not _REAL_FOOD_VENUE_WORD_RE.search(name):
        if not any(
            any(k in lbl for k in ("Restaurant", "Bakery", "Cafe", "Coffee", "Deli", "Supermarket", "Grocery"))
            for lbl in labels
        ):
            return None
    if labels == ["Community and Government > Education > College and University > College Cafeteria"]:
        if re.search(r"\b(resting\s+area|study\s+lounge|student\s+lounge|faculty\s+club\s+lounge|naia\s+lounge)\b", name, re.I):
            return None

    match: TaxonomyMatch | None = classify_foursquare(labels, cat_ids, name)
    if match is None:
        return None

    is_non_storefront = (
        match.domain == "transit"
        or match.code in _NON_STOREFRONT_CODES
        or _is_food_truck_or_stand(labels, name)
    )

    if d_created < "2023-01-01" and not has_addr and not has_tel_web and not is_non_storefront:
        return None

    flags: list[str] = []
    if not has_addr:
        flags.append("missing_street_address")
    if not has_tel_web:
        flags.append("missing_phone_and_website")
    if d_refreshed < "2023-01-01":
        flags.append("2020_2022_pandemic_era_unrefreshed")

    if d_refreshed >= "2025-01-01":
        w = 1.00 - (0.04 if not has_addr else 0.0) - (0.04 if not has_tel_web else 0.0)
        freshness_weight = round(w, 2)
        staleness_tier = (
            "medium_confidence_active"
            if (not has_addr and not has_tel_web and not is_non_storefront)
            else "high_confidence_active"
        )
    elif d_refreshed >= "2024-06-01":
        w = 0.94 - (0.05 if not has_addr else 0.0) - (0.05 if not has_tel_web else 0.0)
        freshness_weight = round(w, 2)
        staleness_tier = "high_confidence_active"
    elif d_refreshed >= "2023-09-01":
        w = 0.88 - (0.06 if not has_addr else 0.0) - (0.06 if not has_tel_web else 0.0)
        freshness_weight = round(w, 2)
        staleness_tier = "medium_confidence_active"
    else:
        freshness_weight = 0.70
        staleness_tier = "stale_pending_verification"

    lat = round(float(lat_raw), 7)
    lon = round(float(lon_raw), 7)
    locality = _clean_str(locality_raw) or None
    region = _clean_str(region_raw) or None
    postcode = _clean_str(postcode_raw) or None

    return {
        "fsq_place_id": str(pid_raw),
        "name": name,
        "lat": lat,
        "lon": lon,
        "address": addr,
        "city": locality,
        "region": region,
        "postcode": postcode,
        "tel": tel,
        "website": website,
        "date_created": d_created,
        "date_refreshed": d_refreshed,
        "fsq_category_ids": cat_ids,
        "fsq_category_labels": labels,
        "primary_category": labels[0] if labels else "",
        "domain": match.domain,
        "group": match.group,
        "type_code": match.code,
        "type_path": match.path,
        "secondary_type_code": match.secondary_code,
        "is_generic": match.is_generic,
        "legacy_cat": match.legacy_cat,
        "is_strict": match.legacy_cat == "strict",
        "is_broad": match.domain == "food",
        "is_bar_only": match.code == 523,
        "is_recommended_active": True,
        "staleness_tier": staleness_tier,
        "freshness_weight": freshness_weight,
        "staleness_flags": sorted(set(flags)),
        "_addr_key": normalize_address(addr),
        "_norm_name": normalize_name_collapsed(name),
        "_ghost_scope": ghost_suppression_scope_key(match.code),
    }


def _finalize_fsq_for_site(
    candidates: list[tuple[dict[str, Any], float]],
) -> list[dict[str, Any]]:
    """Apply domain-scoped ghost suppression and within-domain duplicate collapse."""
    if not candidates:
        return []

    fresh_by_scoped_addr: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for base_rec, _ in candidates:
        gscope = base_rec["_ghost_scope"]
        hnum, sroot = base_rec["_addr_key"]
        if gscope and hnum and sroot and base_rec["date_refreshed"] >= "2024-06-01":
            fresh_by_scoped_addr[(gscope, hnum, sroot)].append(base_rec)

    kept_after_demotion: list[tuple[dict[str, Any], float]] = []
    for base_rec, dist_m in candidates:
        if base_rec["date_refreshed"] < "2023-09-01":
            gscope = base_rec["_ghost_scope"]
            hnum, sroot = base_rec["_addr_key"]
            skey = (gscope, hnum, sroot) if (gscope and hnum and sroot) else None
            if skey is not None and skey in fresh_by_scoped_addr:
                my_norm = base_rec["_norm_name"]
                pool = fresh_by_scoped_addr[skey]
                diff_others = [o for o in pool if o["_norm_name"] != my_norm]
                if diff_others:
                    distinct_fresh = {o["_norm_name"] for o in pool if o["_norm_name"]}
                    is_multi_tenant_hub = len(distinct_fresh) >= 4
                    if not is_multi_tenant_hub or any(
                        haversine_m(base_rec["lat"], base_rec["lon"], o["lat"], o["lon"]) <= 20.0
                        for o in diff_others
                    ):
                        continue
        kept_after_demotion.append((base_rec, dist_m))

    kept_after_demotion.sort(
        key=lambda item: (
            item[0]["freshness_weight"],
            1 if item[0]["address"] else 0,
            1 if (item[0]["tel"] or item[0]["website"]) else 0,
            item[0]["date_refreshed"],
            item[0]["date_created"],
        ),
        reverse=True,
    )

    kept_by_dom_name: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    final_active: list[dict[str, Any]] = []

    for base_rec, dist_m in kept_after_demotion:
        nn = base_rec["_norm_name"]
        dom = base_rec["domain"]
        if nn:
            key = (dom, nn)
            dup_thresh_m = 12.0 if dom == "transit" else 35.0
            if any(
                haversine_m(base_rec["lat"], base_rec["lon"], prev["lat"], prev["lon"]) <= dup_thresh_m
                for prev in kept_by_dom_name[key]
            ):
                continue
            kept_by_dom_name[key].append(base_rec)

        out_rec = {k: v for k, v in base_rec.items() if not k.startswith("_")}
        out_rec["distance_m"] = round(dist_m, 2)
        final_active.append(out_rec)

    final_active.sort(key=lambda r: (r["distance_m"], r["fsq_place_id"]))
    return final_active


def _query_fsq_shard(
    fid: int,
    sids: list[str],
    sites_coords: dict[str, tuple[float, float]],
    shard_url_tmpl: str,
    radius_m: float,
    bbox_pad_m: float,
) -> tuple[int, list[dict[str, Any]]]:
    shard_url = shard_url_tmpl.format(fid=fid)
    boxes = _cluster_tight_bboxes(sids, sites_coords, bbox_pad_m=bbox_pad_m)

    min_lat_all = min(b[0] for b in boxes)
    max_lat_all = max(b[1] for b in boxes)
    min_lon_all = min(b[2] for b in boxes)
    max_lon_all = max(b[3] for b in boxes)

    or_clauses = [
        f"(latitude BETWEEN {lat_lo:.5f} AND {lat_hi:.5f} AND longitude BETWEEN {lon_lo:.5f} AND {lon_hi:.5f})"
        for lat_lo, lat_hi, lon_lo, lon_hi in boxes
    ]
    where_bbox = " OR ".join(or_clauses)

    sql = f"""
        SELECT fsq_place_id, name, latitude, longitude, address, locality, region,
               postcode, date_created, date_refreshed, tel, website,
               fsq_category_ids, fsq_category_labels
        FROM read_parquet('{shard_url}')
        WHERE date_closed IS NULL
          AND (
              date_refreshed >= '2023-01-01'
              OR (
                  date_created >= '2022-01-01'
                  AND address IS NOT NULL
                  AND (tel IS NOT NULL OR website IS NOT NULL)
              )
          )
          AND latitude BETWEEN {min_lat_all:.5f} AND {max_lat_all:.5f}
          AND longitude BETWEEN {min_lon_all:.5f} AND {max_lon_all:.5f}
          AND ({where_bbox})
    """

    shard_site_bounds: list[tuple[float, float, float, float]] = []
    for sid in sids:
        clat, clon = sites_coords[sid]
        dlat = radius_m / 111320.0 + 0.0005
        dlon = radius_m / (111320.0 * max(1e-6, abs(math.cos(math.radians(clat))))) + 0.0005
        shard_site_bounds.append((clat, clon, dlat, dlon))

    con = duckdb.connect()
    try:
        con.execute("LOAD httpfs; SET threads=4;")
        raw_tuples = con.execute(sql).fetchall()
        kept_rows: list[dict[str, Any]] = []
        for tup in raw_tuples:
            lat_f = tup[2]
            lon_f = tup[3]
            if lat_f is None or lon_f is None:
                continue
            in_radius = False
            for clat, clon, dlat, dlon in shard_site_bounds:
                if abs(lat_f - clat) <= dlat and abs(lon_f - clon) <= dlon:
                    if haversine_m(clat, clon, lat_f, lon_f) <= radius_m:
                        in_radius = True
                        break
            if not in_radius:
                continue

            prep = _prepare_unique_fsq_tuple(tup)
            if prep is not None:
                kept_rows.append(prep)

        return len(raw_tuples), kept_rows
    finally:
        con.close()


def fetch_foursquare_for_sites(
    sites: Sequence[dict[str, Any]],
    *,
    release: str = DEFAULT_FSQ_RELEASE,
    sample_url: str | None = None,
    shard_url_tmpl: str | None = None,
    radius_m: float = RAW_FETCH_RADIUS_M,
    bbox_pad_m: float = RAW_BBOX_PAD_M,
    max_workers: int = 4,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch and classify Foursquare OS Places within `radius_m` for the given sites."""
    if not sites:
        return {}

    s_url = sample_url or f"https://data.source.coop/fused/fsq-os-places/{release}/places/_sample"
    s_tmpl = shard_url_tmpl or f"https://data.source.coop/fused/fsq-os-places/{release}/places/{{fid}}.parquet"

    sites_coords = {str(s["id"]): (float(s["lat"]), float(s["lon"])) for s in sites}
    shard_to_sites = discover_fsq_shards(sites_coords, sample_url=s_url, bbox_pad_m=bbox_pad_m)
    queried_shards = sorted(shard_to_sites.keys())

    active_by_pid: dict[str, dict[str, Any]] = {}
    if len(queried_shards) == 1:
        fid = queried_shards[0]
        _, kept = _query_fsq_shard(fid, shard_to_sites[fid], sites_coords, s_tmpl, radius_m, bbox_pad_m)
        for rec in kept:
            active_by_pid[rec["fsq_place_id"]] = rec
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(queried_shards) or 1)) as ex:
            futures = {
                ex.submit(_query_fsq_shard, fid, shard_to_sites[fid], sites_coords, s_tmpl, radius_m, bbox_pad_m): fid
                for fid in queried_shards
            }
            for fut in concurrent.futures.as_completed(futures):
                _, kept = fut.result()
                for rec in kept:
                    active_by_pid[rec["fsq_place_id"]] = rec

    results: dict[str, list[dict[str, Any]]] = {}
    for sid, (clat, clon) in sites_coords.items():
        candidates: list[tuple[dict[str, Any], float]] = []
        dlat = radius_m / 111320.0 + 0.0005
        dlon = radius_m / (111320.0 * max(1e-6, abs(math.cos(math.radians(clat))))) + 0.0005
        for prep in active_by_pid.values():
            if abs(prep["lat"] - clat) <= dlat and abs(prep["lon"] - clon) <= dlon:
                dist_m = haversine_m(clat, clon, prep["lat"], prep["lon"])
                if dist_m <= radius_m:
                    candidates.append((prep, dist_m))

        results[sid] = _finalize_fsq_for_site(candidates)

    return results
