"""Chewing Distance — Multi-source POI conflation & lossless walkable street-network package."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "3.0.0"

_EXPORTS: dict[str, tuple[str, str]] = {
    "CORE_CLIP_RADIUS_M": (".constants", "CORE_CLIP_RADIUS_M"),
    "EXPORT_POI_RADIUS_M": (".constants", "EXPORT_POI_RADIUS_M"),
    "EXPORT_WALK_RADIUS_M": (".constants", "EXPORT_WALK_RADIUS_M"),
    "HS_CORE_CLIP_RADIUS_M": (".constants", "HS_CORE_CLIP_RADIUS_M"),
    "MAX_POI_SNAP_M": (".constants", "MAX_POI_SNAP_M"),
    "RAW_BBOX_PAD_M": (".constants", "RAW_BBOX_PAD_M"),
    "RAW_FETCH_RADIUS_M": (".constants", "RAW_FETCH_RADIUS_M"),
    "TAXONOMY_DOMAINS": (".constants", "TAXONOMY_DOMAINS"),
    "chain_brand_key": (".conflation", "chain_brand_key"),
    "clean_dba_name": (".conflation", "clean_dba_name"),
    "conflate_campus_pois": (".conflation", "conflate_campus_pois"),
    "conflate_multi_domain_pois": (".conflation", "conflate_multi_domain_pois"),
    "harmonize_category": (".conflation", "harmonize_category"),
    "is_chain_venue": (".conflation", "is_chain_venue"),
    "is_dining_hall": (".conflation", "is_dining_hall"),
    "is_restricted_poi": (".conflation", "is_restricted_poi"),
    "normalize_address": (".conflation", "normalize_address"),
    "normalize_domain": (".conflation", "normalize_domain"),
    "normalize_name": (".conflation", "normalize_name"),
    "normalize_phone": (".conflation", "normalize_phone"),
    "prepare_candidate": (".conflation", "prepare_candidate"),
    "records_match": (".conflation", "records_match"),
    "repair_mojibake": (".conflation", "repair_mojibake"),
    "resolve_entities": (".conflation", "resolve_entities"),
    "bbox_around": (".geo", "bbox_around"),
    "dist_to_rings_m": (".geo", "dist_to_rings_m"),
    "haversine_m": (".geo", "haversine_m"),
    "point_in_ring": (".geo", "point_in_ring"),
    "STEPS_SPEED_MPS": (".graph", "STEPS_SPEED_MPS"),
    "WALK_SPEED_MPS": (".graph", "WALK_SPEED_MPS"),
    "CompressedWalkNetwork": (".graph", "CompressedWalkNetwork"),
    "FastGraphSnapper": (".graph", "FastGraphSnapper"),
    "build_compressed_walk_network": (".graph", "build_compressed_walk_network"),
    "compute_border_origin": (".graph", "compute_border_origin"),
    "compute_border_origin_from_graph": (".graph", "compute_border_origin_from_graph"),
    "CURATED_SITES": (".merge_all", "CURATED_SITES"),
    "GRAD_ONLY_SITES": (".validate", "GRAD_ONLY_SITES"),
    "LEGACY_MISNAMED_SLUGS": (".validate", "LEGACY_MISNAMED_SLUGS"),
    "URBAN_BLOCK_ALLOWLIST": (".validate", "URBAN_BLOCK_ALLOWLIST"),
    "build_v3_split_release": (".merge_all", "build_v3_split_release"),
    "compute_site_index_row": (".merge_all", "compute_site_index_row"),
    "fetch_sites": (".fetch", "fetch_sites"),
    "ingest_v3": (".ingest_v3", "ingest_v3"),
    "merge_all_sites": (".merge_all", "merge_all_sites"),
    "ValidationReport": (".validate", "ValidationReport"),
    "has_mojibake": (".validate", "has_mojibake"),
    "validate_data_dir": (".validate", "validate_data_dir"),
    "validate_index": (".validate", "validate_index"),
    "validate_site_bundle": (".validate", "validate_site_bundle"),
}

__all__ = ["__version__", *_EXPORTS.keys()]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(import_module(mod_name, __name__), attr_name)
    globals()[name] = value
    return value
