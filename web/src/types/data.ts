export type LatLon = [number, number];

export type SeedTuple = [nodeId: number, distM: number, timeS: number];

export type RawEdge = [
  u: number,
  v: number,
  distM: number,
  timeS: number,
  via?: LatLon[],
  isSteps?: number | boolean,
];

export interface PointSnapSpec {
  edge_idx: number;
  frac_from_u: number;
  snap_lat: number;
  snap_lon: number;
  snap_dist_m: number;
  seeds: SeedTuple[];
}

export interface PointPreset {
  id: string;
  label: string;
  short_label?: string;
  description: string;
  lat: number;
  lon: number;
  snap: PointSnapSpec;
}

export interface BorderOrigin {
  id: string;
  label: string;
  short_label?: string;
  description: string;
  osm_id?: string;
  mode?: string;
  snap_buffer_m?: number;
  valid_until_min?: number;
  bbox?: [number, number, number, number];
  rings: LatLon[][];
  seeds: SeedTuple[];
  interior_edges?: number[];
  crossing_edges?: [number, number, number, number, number][];
  gates?: LatLon[];
}

export interface ContextPolygon {
  id: string;
  label: string;
  osm_id?: string;
  kind?: string;
  rings: LatLon[][];
}

export interface ContextLine {
  id: string;
  label: string;
  kind?: string;
  lines: LatLon[][];
}

export type PoiCategory = 'strict' | 'broad';

export type SourceId = 'osm' | 'overture' | 'foursquare' | 'alltheplaces' | 'gov';

/** Collection ids come from `collections.json`; any slug is valid. */
export type CollectionId = string;

export type TaxonomyDomainId =
  | 'food'
  | 'grocery'
  | 'health'
  | 'transit'
  | 'third_places'
  | 'fitness'
  | 'essentials';

export interface PoiRecord {
  id: string;
  name: string;
  lat: number;
  lon: number;
  cat: PoiCategory;
  /** Canonical v3 taxonomy leaf type code (100..799). Inferred client-side on v2.1 food bundles. */
  t?: number;
  /** Optional secondary taxonomy leaf type code (100..799). */
  t2?: number | null;
  tag?: string;
  src: string[];
  e: number;
  f: number;
  sd: number;
  addr?: string;
  cuisine?: string;
  ch?: number | null;
  dining?: boolean | number;
  rest?: boolean | number;
  sfo?: boolean | number;
  stad?: boolean | number;
}

export interface ConflationStats {
  raw_active_records?: number;
  historical_corroboration_records?: number;
  former_tenant_ghosts_suppressed?: number;
  total_eats_unrestricted?: number;
  strict_unrestricted?: number;
  broad_extra_unrestricted?: number;
  restricted_flagged?: number;
  multi_source_corroborated?: number;
  by_source_coverage?: Record<string, number>;
}

export interface RawSiteBundle {
  id: string;
  name: string;
  short_name?: string;
  subtitle?: string;
  city?: string;
  state?: string;
  group?: string;
  collection?: string | null;
  usnews_rank?: number | null;
  ug_enrollment?: number | null;
  control?: string | null;
  center: LatLon;
  default_zoom?: number;
  radius_m: number;
  stats?: Record<string, number>;
  conflation_stats?: ConflationStats;
  point_presets: PointPreset[];
  border_origins: BorderOrigin[];
  context_polygons?: ContextPolygon[];
  context_lines?: ContextLine[];
  nodes: LatLon[];
  edges: RawEdge[];
  pois: PoiRecord[];
}

/** v3.0 split-bundle graph shard (`sites/<id>/graph.<graph_hash>.json`), where `pois` may be omitted. */
export type RawSiteGraphBundle = Omit<RawSiteBundle, 'pois'> & {
  pois?: PoiRecord[];
};

/** v3.0 split-bundle domain POI shard (`sites/<id>/pois.<domain>.<poi_hash>.json`). */
export type RawDomainPoisPayload =
  | PoiRecord[]
  | {
      domain?: string;
      pois: PoiRecord[];
      conflation_stats?: ConflationStats;
    };

export interface IndexedBorderOrigin extends BorderOrigin {
  interiorSet: Set<number>;
}

export interface IndexedSite extends RawSiteBundle {
  adjHead: Int32Array;
  adjNext: Int32Array;
  adjTo: Int32Array;
  adjEdgeIdx: Int32Array;
  adjSegD: Float64Array;
  adjSegT: Float64Array;
  edgePolys: LatLon[][];
  edgeCumD: Float64Array[];
  segGrid: Map<string, [edgeIdx: number, segIdx: number][]>;
  presetsById: Record<string, PointPreset>;
  bordersById: Record<string, IndexedBorderOrigin>;
  /** Tracks which taxonomy domains (`food`, `grocery`, ...) are currently merged onto `pois`. */
  loadedDomains?: Set<string>;
  /** True when loaded from a v3.0 split `graph.<hash>.json` bundle. */
  isSplitBundle?: boolean;
}

export interface DijkstraResult {
  bestT: Float64Array;
  bestD: Float64Array;
  parentNode: Int32Array;
  parentEdge: Int32Array;
}

export interface SnapResult {
  lat: number;
  lon: number;
  snapLat: number;
  snapLon: number;
  snapDistM: number;
  edgeIdx: number;
  fracFromU: number;
  seeds: SeedTuple[];
}

export interface CustomOriginPin extends SnapResult {
  siteKey: string;
}

export type ResolvedOrigin =
  | {
      kind: 'border';
      id: string;
      border: IndexedBorderOrigin;
      label: string;
      description: string;
      seeds: SeedTuple[];
      interiorSet: Set<number>;
    }
  | {
      kind: 'point' | 'custom';
      id: string;
      label: string;
      description: string;
      lat: number;
      lon: number;
      snapLat: number;
      snapLon: number;
      edgeIdx: number;
      fracFromU: number;
      seeds: SeedTuple[];
      interiorSet: null;
    };

export interface EvaluatedPoi {
  poi: PoiRecord;
  walkMin: number;
  walkDistM: number;
  crowM: number;
  reachable: boolean;
  crowTrap: boolean;
}

export interface RoutingKpiStats {
  reachableCount: number;
  strictCount: number;
  sweetCount: number;
  coffeeCount?: number;
  bobaCount?: number;
  bakerySweetCount?: number;
  indieCount: number;
  indiePct: number;
  osmBaselineCount: number;
  barrierTrapCount: number;
  elapsedMs: number;
}

export interface MetricBreakdownEntry {
  border_5m?: number;
  border_10m?: number;
  border_15m?: number;
  point_5m?: number;
  point_10m?: number;
  point_15m?: number;
  lunch_bell?: number;
  border?: number;
  point?: number;
  center?: number;
  count?: number;
  indie_pct_10m?: number;
  curve_border_0_25?: number[];
  curve_point_0_25?: number[];
}

export type MetricCountOrEntry = number | number[] | MetricBreakdownEntry;

export interface SiteSummary {
  id: string;
  name: string;
  short_name: string;
  city: string;
  state: string;
  lat: number;
  lon: number;
  group: string;
  usnews_rank: number | null;
  primary_border_label: string;
  primary_point_label: string;
  border_5m_broad: number;
  border_10m_broad: number;
  border_10m_strict: number;
  border_15m_broad: number;
  point_5m_broad: number;
  point_10m_broad: number;
  point_10m_strict: number;
  point_15m_broad: number;
  border_crow810_broad: number;
  point_crow810_broad: number;
  border_barrier_lost: number;
  point_barrier_lost: number;
  indie_pct_10m: number;
  total_pool_pois: number;
  // Curves are absent from catalog.json rows until their collection's curve file loads.
  curve_border_broad_0_25?: number[];
  curve_point_broad_0_25?: number[];
  curve_border_strict_0_25?: number[];
  curve_point_strict_0_25?: number[];
  ug_enrollment?: number | null;
  control?: string | null;
  border_10m_per_1k?: number | null;
  point_10m_per_1k?: number | null;
  unique_brands_10m?: number | null;
  valid_until_min?: number | null;
  hash?: string | null;
  bundle?: string | null;

  // v3.0 multi-collection & multi-domain extensions
  collection?: CollectionId | string | null;
  collections?: string[];
  conference?: string | null;
  cohorts?: string[];
  tags?: string[];
  district?: string | null;
  region?: string | null;
  region_sub?: string | null;
  rank_system?: string | null;
  lunch_bell_broad?: number | null;
  lunch_bell_strict?: number | null;
  graph_hash?: string | null;
  poi_hashes?: Record<string, string>;
  domain_10m?: Record<string, MetricCountOrEntry>;
  domain_point_10m?: Record<string, number>;
  domain_15m?: Record<string, number>;
  domain_curves_border?: Record<string, number[]>;
  domain_curves_point?: Record<string, number[]>;
  group_10m?: Record<string, MetricCountOrEntry>;
}

export interface SiteIndexResponse {
  schema_version: string;
  count: number;
  walk_speed_mps: number;
  sites: SiteSummary[];
  /** Present on `catalog.json`: collection ID to the hash of its curve file. */
  curves?: Record<string, string>;
}

export interface CollectionSliceDef {
  id: string;
  label: string;
  kind: 'conference' | 'cohort' | 'control' | 'region' | 'region_sub' | 'district' | string;
  count: number;
  site_ids: string[];
}

/** Presentation settings for a collection (all optional; see `getCollectionProfile`). */
export interface CollectionDisplay {
  title?: string;
  leaderboard_prefix?: string;
  default_leaderboard_title?: string;
  studio_title?: string;
  /** Singular / plural noun for one site, e.g. `campus` / `campuses`, `school` / `schools`. */
  site_noun?: [string, string];
  /** Rank shown in tables and pills, when the collection has one. */
  rank?: { column: string; pill: string; axis: string; source: string } | null;
  /** Enrollment shown next to sites, when the collection has one. */
  enrollment?: { noun: string; axis: string; per_1k_label: string } | null;
  /** `"us"` for the national map with inset, a fixed view, or omitted to fit the sites. */
  map?: 'us' | { center: [number, number]; zoom: number; label?: string };
  /** Offer the US state filter (national collections). */
  state_filter?: boolean;
  /** Show `control` (Public/Private) next to sites. */
  show_control?: boolean;
  /** Legend label per control value; sites without a control use `default_control`. */
  control_labels?: Record<string, string>;
  default_control?: string;
  /** Slice kinds whose labels tag a site (badges, search); omitted = conference tags file. */
  tag_slice_kinds?: string[];
  /** Curated primary filter pills; omitted = "All" plus every non-district slice. */
  pills?: { id: string; label: string; slice?: string }[];
  /** Label for the secondary slice dropdown. */
  more_slices_label?: string;
  /** Short note shown above the leaderboard. */
  note?: string;
}

export interface CollectionDef {
  id: CollectionId;
  name: string;
  short_name: string;
  kind?: string;
  display?: CollectionDisplay;
  description: string;
  default_metric: string;
  denominator: 'per_1k_ug' | 'none' | string;
  default_break_mins?: number;
  default_dwell_mins?: number;
  manifest_files?: string[];
  conference_tags_file?: string;
  count: number;
  site_ids: string[];
  slices: CollectionSliceDef[];
}

export interface CollectionsManifest {
  schema_version: string;
  legacy_slug_map?: Record<string, string>;
  collections: CollectionDef[];
}

export interface SiteGroupMetricRecord {
  border_10m: number;
  point_10m?: number;
  border_15m?: number;
  lunch_bell?: number;
  indie_pct_10m?: number;
  curve_border_0_25?: number[];
  curve_point_0_25?: number[];
}

/** `[border_10m, point_10m, border_15m, lunch]` (lunch = border count within 12.5 min). */
export type MetricTuple = [number, number, number, number];

export type TypeMetricsStatus = 'idle' | 'loading' | 'ready' | 'unavailable';

/**
 * Lazily loaded `metrics_types.json` (schema 3.1, counting = primary_type):
 * `bySite[siteId][typeCode] = MetricTuple`, sparse (a missing code means 0).
 */
export interface TypeMetricsState {
  status: TypeMetricsStatus;
  bySite: Record<string, Record<number, MetricTuple>>;
}

/** Normalized lookup: `bySite[siteId][groupPath] = SiteGroupMetricRecord` */
export interface NormalizedGroupMetrics {
  bySite: Record<string, Record<string, SiteGroupMetricRecord>>;
  populatedGroups: Set<string>;
  fromRemote: boolean;
  /** Per-type national numbers; fetched on first need, absent until requested. */
  typeMetrics?: TypeMetricsState;
  arrivalMetrics?: import('../utils/metricEngine').ArrivalMetricsState;
}

export type AppView = 'map' | 'rankings' | 'compare';
export type CategoryMode = 'broad' | 'strict' | 'sweet';
export type OwnershipMode = 'all' | 'indie' | 'chain';
export type SourceFilter = 'all' | SourceId;
export type BasemapMode = 'dark' | 'streets' | 'satellite';
export type ThemeMode = 'dark' | 'light';
export type ScaleMode = 'linear' | 'log';
export type CohortFilter =
  | 'all'
  | 'uc'
  | 'top50'
  | 'top200'
  | 'public'
  | 'private'
  | 'hs';
