"""Unified reproducible data fetch package for Chewing Distance v3.

Coordinates extraction across:
  - OpenStreetMap (via QLever osm-planet)
  - Overture Maps Foundation GeoParquet (via DuckDB)
  - Foursquare Open Source Places (via DuckDB)
  - AllThePlaces PMTiles v3 (via pure-Python HTTP range batch reader)

Writes ONE unified per-site raw layout:
  `<raw_dir>/<site_id>/{osm.json, overture.json, fsq.json, atp.json, meta.json}`
"""

from __future__ import annotations

from .alltheplaces import fetch_alltheplaces_for_sites
from .foursquare import fetch_foursquare_for_sites
from .osm import fetch_osm_for_site, fetch_osm_for_sites
from .overture import fetch_overture_for_sites
from .runner import (
    DEFAULT_RAW_DIR,
    VALID_SOURCES,
    compute_manifest_hash,
    fetch_sites,
    is_site_fetch_complete,
    write_lf_json_atomic,
)

__all__ = [
    "DEFAULT_RAW_DIR",
    "VALID_SOURCES",
    "compute_manifest_hash",
    "fetch_alltheplaces_for_sites",
    "fetch_foursquare_for_sites",
    "fetch_osm_for_site",
    "fetch_osm_for_sites",
    "fetch_overture_for_sites",
    "fetch_sites",
    "is_site_fetch_complete",
    "write_lf_json_atomic",
]
