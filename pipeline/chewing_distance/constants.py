"""Single source of truth for v3 extraction/export radii, and taxonomy domains."""

from __future__ import annotations

RAW_FETCH_RADIUS_M = 5000.0
RAW_BBOX_PAD_M = 5150.0
EXPORT_WALK_RADIUS_M = 3200.0
EXPORT_POI_RADIUS_M = 3300.0
CORE_CLIP_RADIUS_M = 850.0
HS_CORE_CLIP_RADIUS_M = 450.0
MAX_POI_SNAP_M = 350.0

TAXONOMY_DOMAINS: tuple[str, ...] = (
    "food",
    "grocery",
    "health",
    "transit",
    "third_places",
    "fitness",
    "essentials",
)

# Pinned source releases & URLs for reproducible fetching
DEFAULT_OVERTURE_RELEASE: str = "2026-10-21.0"
DEFAULT_OVERTURE_S3_URI: str = (
    f"s3://overturemaps-us-west-2/release/{DEFAULT_OVERTURE_RELEASE}/theme=places/type=place/*"
)
DEFAULT_FSQ_RELEASE: str = "2025-01-10"
DEFAULT_FSQ_SAMPLE_URL: str = (
    f"https://data.source.coop/fused/fsq-os-places/{DEFAULT_FSQ_RELEASE}/places/_sample"
)
DEFAULT_FSQ_SHARD_URL_TMPL: str = (
    f"https://data.source.coop/fused/fsq-os-places/{DEFAULT_FSQ_RELEASE}/places/{{fid}}.parquet"
)
DEFAULT_ATP_RELEASE: str = "2026-10-31-13-32-34"
DEFAULT_ATP_PMTILES_URL: str = (
    f"https://alltheplaces-data.openaddresses.io/runs/{DEFAULT_ATP_RELEASE}/output.pmtiles"
)
DEFAULT_QLEVER_URL: str = "https://qlever.dev/api/osm-planet"
DEFAULT_QLEVER_FALLBACK_URL: str = "https://qlever.cs.uni-freiburg.de/api/osm-planet"

