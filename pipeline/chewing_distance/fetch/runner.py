"""Unified, idempotent, and resumable data fetch runner for Chewing Distance v3.

Coordinates extraction across OSM (QLever), Overture Maps, Foursquare OS Places,
and AllThePlaces PMTiles, writing ONE consistent per-site raw layout into:
  `<raw_dir>/<site_id>/{osm.json, overture.json, fsq.json, atp.json, meta.json}`
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..constants import (
    DEFAULT_ATP_RELEASE,
    DEFAULT_FSQ_RELEASE,
    DEFAULT_OVERTURE_RELEASE,
    DEFAULT_QLEVER_URL,
    RAW_FETCH_RADIUS_M,
)
from ..sites import kinds_for_manifest
from .alltheplaces import fetch_alltheplaces_for_sites
from .foursquare import fetch_foursquare_for_sites
from .osm import fetch_osm_for_sites
from .overture import fetch_overture_for_sites

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent.parent
PIPELINE_DIR = PACKAGE_DIR.parent
DEFAULT_RAW_DIR = PIPELINE_DIR / "cache" / "v3" / "raw"

VALID_SOURCES = ("osm", "overture", "fsq", "atp")


def compute_manifest_hash(site_dict: dict[str, Any]) -> str:
    """Compute deterministic 16-char sha256 hash of a site's manifest entry."""
    meta_bytes = json.dumps(site_dict, sort_keys=True).encode("utf-8")
    return hashlib.sha256(meta_bytes).hexdigest()[:16]


def write_lf_json_atomic(path: Path, payload: Any, *, indent: int | None = None) -> None:
    """Atomically write compact or formatted UTF-8 LF-only JSON."""
    if indent is None:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp_path, path)


def is_valid_source_file(path: Path) -> bool:
    """Return True if path exists, non-empty, and parses as JSON."""
    if not path.is_file():
        return False
    try:
        raw = path.read_bytes()
        if not raw:
            return False
        json.loads(raw.decode("utf-8"))
        return True
    except Exception:
        return False


def is_site_fetch_complete(
    site_dir: Path,
    expected_hash: str,
    sources: Sequence[str],
) -> bool:
    """Return True if site raw directory contains matching meta.json and valid source files."""
    meta_path = site_dir / "meta.json"
    if not is_valid_source_file(meta_path):
        return False

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("manifest_hash") != expected_hash:
            return False
    except Exception:
        return False

    source_file_names = {
        "osm": "osm.json",
        "overture": "overture.json",
        "fsq": "fsq.json",
        "atp": "atp.json",
    }
    for src in sources:
        fname = source_file_names.get(src)
        if not fname or not is_valid_source_file(site_dir / fname):
            return False

    return True


def fetch_sites(
    manifest_path: Path | str,
    *,
    site_ids: Sequence[str] | None = None,
    sources: Sequence[str] = VALID_SOURCES,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    force: bool = False,
    v2_bundles_dir: Path | str | None = None,
    qlever_endpoint: str = DEFAULT_QLEVER_URL,
    overture_release: str = DEFAULT_OVERTURE_RELEASE,
    fsq_release: str = DEFAULT_FSQ_RELEASE,
    atp_release: str = DEFAULT_ATP_RELEASE,
    radius_m: float = RAW_FETCH_RADIUS_M,
) -> dict[str, Any]:
    """
    Fetch requested sources for all (or subset of) sites in manifest into raw layout.
    Idempotent and resumable: skips sites whose raw files match meta and manifest hash.
    """
    m_path = Path(manifest_path)
    if not m_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {m_path}")

    raw_path = Path(raw_dir)
    raw_path.mkdir(parents=True, exist_ok=True)

    manifest_rows: list[dict[str, Any]] = json.loads(m_path.read_text(encoding="utf-8"))
    by_id: dict[str, dict[str, Any]] = {str(r["id"]): dict(r) for r in manifest_rows}
    kinds = kinds_for_manifest(m_path)

    if site_ids is not None:
        target_sids = [sid for sid in site_ids if sid in by_id]
        missing = [sid for sid in site_ids if sid not in by_id]
        if missing:
            logger.warning("Ignoring %d site IDs not present in %s: %s", len(missing), m_path.name, missing)
    else:
        target_sids = list(by_id.keys())

    target_sites = [by_id[sid] for sid in target_sids]
    target_sources = [s.lower() for s in sources if s.lower() in VALID_SOURCES]
    if not target_sources:
        raise ValueError(f"No valid sources specified (allowed: {VALID_SOURCES})")

    pending_sites: list[dict[str, Any]] = []
    skipped_sids: list[str] = []

    for s in target_sites:
        sid = str(s["id"])
        h = compute_manifest_hash(s)
        site_raw_dir = raw_path / sid
        if not force and is_site_fetch_complete(site_raw_dir, h, target_sources):
            skipped_sids.append(sid)
        else:
            pending_sites.append(s)

    logger.info(
        "Fetch plan: %d total sites (%d cached/skipped, %d pending) for sources=%s",
        len(target_sites),
        len(skipped_sids),
        len(pending_sites),
        target_sources,
    )

    fetch_results: dict[str, Any] = {
        "manifest": str(m_path),
        "total_sites": len(target_sites),
        "cached_count": len(skipped_sids),
        "fetched_count": len(pending_sites),
        "sources": target_sources,
        "sites": {},
    }

    for sid in skipped_sids:
        fetch_results["sites"][sid] = {"status": "cached"}

    if not pending_sites:
        return fetch_results

    # 1. OSM
    osm_data_by_site: dict[str, dict[str, Any]] = {}
    if "osm" in target_sources:
        logger.info("Fetching OSM ways & POIs for %d sites...", len(pending_sites))
        osm_data_by_site = fetch_osm_for_sites(
            pending_sites,
            endpoint=qlever_endpoint,
            v2_bundles_dir=v2_bundles_dir,
            kinds=kinds,
        )

    # 2. Overture
    ov_data_by_site: dict[str, list[dict[str, Any]]] = {}
    if "overture" in target_sources:
        logger.info("Fetching Overture POIs for %d sites...", len(pending_sites))
        ov_data_by_site = fetch_overture_for_sites(
            pending_sites,
            release=overture_release,
            radius_m=radius_m,
        )

    # 3. Foursquare
    fsq_data_by_site: dict[str, list[dict[str, Any]]] = {}
    if "fsq" in target_sources:
        logger.info("Fetching Foursquare places for %d sites...", len(pending_sites))
        fsq_data_by_site = fetch_foursquare_for_sites(
            pending_sites,
            release=fsq_release,
            radius_m=radius_m,
        )

    # 4. AllThePlaces
    atp_data_by_site: dict[str, list[dict[str, Any]]] = {}
    if "atp" in target_sources:
        logger.info("Fetching AllThePlaces features for %d sites...", len(pending_sites))
        atp_data_by_site = fetch_alltheplaces_for_sites(
            pending_sites,
            release=atp_release,
            radius_m=radius_m,
        )

    # Atomically write per-site raw layout
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for s in pending_sites:
        sid = str(s["id"])
        site_raw_dir = raw_path / sid
        site_raw_dir.mkdir(parents=True, exist_ok=True)
        h = compute_manifest_hash(s)

        meta_path = site_raw_dir / "meta.json"
        existing_meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                existing_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        sources_meta = existing_meta.get("sources", {})

        if "osm" in target_sources:
            osm_obj = osm_data_by_site.get(sid, {})
            write_lf_json_atomic(site_raw_dir / "osm.json", osm_obj)
            sources_meta["osm"] = {
                "endpoint": qlever_endpoint,
                "ways_count": len(osm_obj.get("ways") or []),
                "osm_pois_count": len(osm_obj.get("osm_pois") or []),
            }

        if "overture" in target_sources:
            ov_list = ov_data_by_site.get(sid, [])
            write_lf_json_atomic(site_raw_dir / "overture.json", ov_list)
            sources_meta["overture"] = {
                "release": overture_release,
                "count": len(ov_list),
            }

        if "fsq" in target_sources:
            fsq_list = fsq_data_by_site.get(sid, [])
            write_lf_json_atomic(site_raw_dir / "fsq.json", fsq_list)
            sources_meta["foursquare"] = {
                "release": fsq_release,
                "count": len(fsq_list),
            }

        if "atp" in target_sources:
            atp_list = atp_data_by_site.get(sid, [])
            write_lf_json_atomic(site_raw_dir / "atp.json", atp_list)
            sources_meta["alltheplaces"] = {
                "release": atp_release,
                "count": len(atp_list),
            }

        site_meta_payload = {
            "site_id": sid,
            "collection": s.get("collection") or "universities",
            "kind": kinds.get(sid),
            "fetched_at_utc": now_iso,
            "radius_m": radius_m,
            "manifest_hash": h,
            "sources": sources_meta,
        }
        write_lf_json_atomic(site_raw_dir / "meta.json", site_meta_payload, indent=2)

        fetch_results["sites"][sid] = {
            "status": "fetched",
            "sources": sources_meta,
        }

    return fetch_results
