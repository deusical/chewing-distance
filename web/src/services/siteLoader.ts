import { indexSiteGraph } from '../engine/router';
import { EMPTY_COLLECTIONS } from '../utils/collections';
import { getDomainCoverage } from '../utils/domainCoverage';
import {
  enrichPoiTaxonomy,
  getDomainById,
  getRequiredDomainsForLens,
  TAXONOMY_DOMAINS,
} from '../utils/taxonomy';
import { LEGACY_SITE_ALIASES } from '../utils/urlState';
import type {
  CollectionsManifest,
  IndexedSite,
  MetricTuple,
  NormalizedGroupMetrics,
  PoiRecord,
  RawDomainPoisPayload,
  RawSiteBundle,
  RawSiteGraphBundle,
  SiteGroupMetricRecord,
  SiteIndexResponse,
  SiteSummary,
  TaxonomyDomainId,
  TypeMetricsState,
} from '../types/data';

export function resolveDataBaseUrl(raw?: string): string {
  const trimmed = raw?.trim();
  const base = trimmed && trimmed.length > 0 ? trimmed : '/data';
  return base.replace(/\/+$/, '') || '/';
}

/** Published releases use content-hashed paths, including the live dev proxy. */
function usesPublishedPaths(base: string): boolean {
  return /^https?:\/\//i.test(base) || base === '/live-data';
}

export function resolveSiteBundleUrl(
  baseUrl: string,
  siteId: string,
  summary?: Pick<SiteSummary, 'bundle' | 'hash'> | null,
): string {
  const cleanBase = resolveDataBaseUrl(baseUrl);
  const customBundle = summary?.bundle?.trim();
  if (customBundle) {
    return `${cleanBase}/${customBundle.replace(/^\/+/, '')}`;
  }
  const hash = summary?.hash?.trim();
  if (hash) {
    if (usesPublishedPaths(cleanBase)) {
      return `${cleanBase}/sites/${encodeURIComponent(siteId)}.${encodeURIComponent(hash)}.json`;
    }
    return `${cleanBase}/sites/${encodeURIComponent(siteId)}.json?v=${encodeURIComponent(hash)}`;
  }
  return `${cleanBase}/sites/${encodeURIComponent(siteId)}.json`;
}

/**
 * Resolves a v3.0 split-bundle street graph URL:
 *   - Remote http(s): `<base>/sites/<id>/graph.<graph_hash>.json`
 *   - Local dev:      `<base>/sites/<id>/graph.json?v=<graph_hash>`
 */
export function resolveSiteGraphUrl(
  baseUrl: string,
  siteId: string,
  graphHash?: string | null,
): string {
  const cleanBase = resolveDataBaseUrl(baseUrl);
  const sid = encodeURIComponent(siteId);
  const h = graphHash?.trim();
  if (h) {
    if (usesPublishedPaths(cleanBase)) {
      return `${cleanBase}/sites/${sid}/graph.${encodeURIComponent(h)}.json`;
    }
    return `${cleanBase}/sites/${sid}/graph.json?v=${encodeURIComponent(h)}`;
  }
  return `${cleanBase}/sites/${sid}/graph.json`;
}

/**
 * Resolves a v3.0 split-bundle per-domain POI shard URL:
 *   - Remote http(s): `<base>/sites/<id>/pois.<domain>.<poi_hash>.json`
 *   - Local dev:      `<base>/sites/<id>/pois.<domain>.json?v=<poi_hash>`
 */
export function resolveSiteDomainPoisUrl(
  baseUrl: string,
  siteId: string,
  domain: string,
  poiHash?: string | null,
): string {
  const cleanBase = resolveDataBaseUrl(baseUrl);
  const sid = encodeURIComponent(siteId);
  const dom = encodeURIComponent(domain);
  const h = poiHash?.trim();
  if (h) {
    if (usesPublishedPaths(cleanBase)) {
      return `${cleanBase}/sites/${sid}/pois.${dom}.${encodeURIComponent(h)}.json`;
    }
    return `${cleanBase}/sites/${sid}/pois.${dom}.json?v=${encodeURIComponent(h)}`;
  }
  return `${cleanBase}/sites/${sid}/pois.${dom}.json`;
}

export function assertJsonResponse(res: Response, label: string): void {
  const contentType = (res.headers.get('content-type') ?? '').toLowerCase();
  if (contentType.includes('text/html')) {
    throw new Error(
      `${label} returned HTML instead of JSON — the data file may be missing.`,
    );
  }
}

function isJsonResponse(res: Response): boolean {
  const contentType = (res.headers.get('content-type') ?? '').toLowerCase();
  return res.ok && !contentType.includes('text/html');
}

// ============================================================================
// Group Metrics Normalizer (supports compact tuple fallback + flexible v3 R2 JSON)
// ============================================================================

function parseSingleMetricValue(raw: unknown): SiteGroupMetricRecord | null {
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    return { border_10m: raw };
  }
  if (Array.isArray(raw) && raw.length >= 1 && typeof raw[0] === 'number') {
    return {
      border_10m: raw[0],
      point_10m: typeof raw[1] === 'number' ? raw[1] : undefined,
      border_15m: typeof raw[2] === 'number' ? raw[2] : undefined,
      lunch_bell: typeof raw[3] === 'number' ? raw[3] : undefined,
    };
  }
  if (raw && typeof raw === 'object') {
    const obj = raw as Record<string, unknown>;
    const b10 =
      obj.border_10m ?? obj.border ?? obj.count ?? obj.b10 ?? obj.border_10m_count;
    if (typeof b10 === 'number' && Number.isFinite(b10)) {
      const p10 = obj.point_10m ?? obj.point ?? obj.center ?? obj.p10;
      const b15 = obj.border_15m ?? obj.b15;
      const lb = obj.lunch_bell ?? obj.lunch_12_5m ?? obj.lunch;
      const ind = obj.indie_pct_10m ?? obj.indie_pct;
      return {
        border_10m: b10,
        point_10m: typeof p10 === 'number' ? p10 : undefined,
        border_15m: typeof b15 === 'number' ? b15 : undefined,
        lunch_bell: typeof lb === 'number' ? lb : undefined,
        indie_pct_10m: typeof ind === 'number' ? ind : undefined,
        curve_border_0_25: Array.isArray(obj.curve_border_0_25)
          ? (obj.curve_border_0_25 as number[])
          : undefined,
        curve_point_0_25: Array.isArray(obj.curve_point_0_25)
          ? (obj.curve_point_0_25 as number[])
          : undefined,
      };
    }
  }
  return null;
}

export function normalizeGroupMetricsPayload(
  raw: unknown,
  base?: NormalizedGroupMetrics,
  fromRemote = false,
): NormalizedGroupMetrics {
  const bySite: Record<string, Record<string, SiteGroupMetricRecord>> = {};
  const populatedGroups = new Set<string>();

  if (base) {
    for (const [sid, grpMap] of Object.entries(base.bySite)) {
      bySite[sid] = { ...grpMap };
    }
    for (const g of base.populatedGroups) {
      populatedGroups.add(g);
    }
  }

  const put = (siteId: string, groupPath: string, val: unknown) => {
    const parsed = parseSingleMetricValue(val);
    if (!parsed) return;
    const sid = siteId.trim().toLowerCase();
    const gp = groupPath.trim().toLowerCase();
    if (!sid || !gp.includes('.')) return;
    if (!bySite[sid]) bySite[sid] = {};
    bySite[sid][gp] = parsed;
    populatedGroups.add(gp);
  };

  if (raw && typeof raw === 'object') {
    const root = raw as Record<string, unknown>;

    // Shape 1: `{ sites: [ { id: 'uc_berkeley', groups: { 'food.boba': ... } } ] }` or `{ sites: { uc_berkeley: { 'food.boba': ... } } }`
    if (Array.isArray(root.sites)) {
      for (const item of root.sites) {
        if (!item || typeof item !== 'object') continue;
        const row = item as Record<string, unknown>;
        const sid = typeof row.id === 'string' ? row.id : '';
        if (!sid) continue;
        const groupsObj =
          (row.groups as Record<string, unknown> | undefined) ??
          (row.group_10m as Record<string, unknown> | undefined) ??
          row;
        for (const [k, v] of Object.entries(groupsObj)) {
          if (k.includes('.')) put(sid, k, v);
        }
      }
    } else if (root.sites && typeof root.sites === 'object') {
      for (const [sid, grpMap] of Object.entries(
        root.sites as Record<string, unknown>,
      )) {
        if (!grpMap || typeof grpMap !== 'object') continue;
        for (const [gp, v] of Object.entries(grpMap as Record<string, unknown>)) {
          put(sid, gp, v);
        }
      }
    }

    // Shape 2: `{ groups: { 'food.boba': { uc_berkeley: 42 } } }` (group-major) or the
    // pipeline's `build-v3` output `{ groups: { uc_berkeley: { 'food.boba': [b10, p10] } } }`
    // (site-major). Group paths are dotted and site ids never are, so the key decides.
    if (root.groups && typeof root.groups === 'object') {
      for (const [outerKey, innerMap] of Object.entries(
        root.groups as Record<string, unknown>,
      )) {
        if (!innerMap || typeof innerMap !== 'object' || Array.isArray(innerMap)) continue;
        const groupMajor = outerKey.includes('.');
        for (const [innerKey, v] of Object.entries(
          innerMap as Record<string, unknown>,
        )) {
          if (groupMajor) put(innerKey, outerKey, v);
          else put(outerKey, innerKey, v);
        }
      }
    }

    // Shape 3: Direct map either `{ uc_berkeley: { 'food.boba': ... } }` or `{ 'food.boba': { uc_berkeley: ... } }`
    for (const [k1, v1] of Object.entries(root)) {
      if (
        k1 === 'schema_version' ||
        k1 === 'sites' ||
        k1 === 'groups' ||
        !v1 ||
        typeof v1 !== 'object' ||
        Array.isArray(v1)
      ) {
        continue;
      }
      if (k1.includes('.')) {
        for (const [sid, v2] of Object.entries(v1 as Record<string, unknown>)) {
          put(sid, k1, v2);
        }
      } else {
        for (const [gp, v2] of Object.entries(v1 as Record<string, unknown>)) {
          if (gp.includes('.')) put(k1, gp, v2);
        }
      }
    }
  }

  return { bySite, populatedGroups, fromRemote };
}

/** No group metrics loaded: every group reads as unavailable. */
export const EMPTY_GROUP_METRICS: NormalizedGroupMetrics = normalizeGroupMetricsPayload(null);

const DATA_BASE = resolveDataBaseUrl(import.meta.env.VITE_DATA_BASE_URL);

let cachedIndex: SiteIndexResponse | null = null;
let inflightIndex: Promise<SiteIndexResponse> | null = null;
const loadedCurves = new Set<string>();
const inflightCurves = new Map<string, Promise<void>>();

let cachedCollections: CollectionsManifest | null = null;
let inflightCollections: Promise<CollectionsManifest> | null = null;

let cachedTypeMetrics: TypeMetricsState | null = null;
let inflightTypeMetrics: Promise<TypeMetricsState> | null = null;

let cachedGroupMetrics: NormalizedGroupMetrics | null = null;
let inflightGroupMetrics: Promise<NormalizedGroupMetrics> | null = null;

const siteCache = new Map<string, IndexedSite>();
const inflightMonolithicSites = new Map<string, Promise<IndexedSite>>();
const inflightSplitGraphs = new Map<string, Promise<IndexedSite>>();
const inflightDomainShards = new Map<string, Promise<PoiRecord[]>>();

function findSummaryForSite(siteId: string): SiteSummary | undefined {
  if (!cachedIndex) return undefined;
  return cachedIndex.sites.find((s) => s.id === siteId);
}

export function __resetSiteLoaderCachesForTests(
  mockIndex: SiteIndexResponse | null = null,
): void {
  cachedIndex = mockIndex;
  inflightIndex = null;
  loadedCurves.clear();
  inflightCurves.clear();
  cachedCollections = null;
  inflightCollections = null;
  cachedGroupMetrics = null;
  inflightGroupMetrics = null;
  cachedTypeMetrics = null;
  inflightTypeMetrics = null;
  siteCache.clear();
  inflightMonolithicSites.clear();
  inflightSplitGraphs.clear();
  inflightDomainShards.clear();
}

async function readPlaceList(path: string): Promise<SiteIndexResponse | null> {
  const res = await fetch(`${DATA_BASE}/${path}`);
  // Releases before catalog.json have only the full index.
  if (res.status === 404 && path === 'catalog.json') return null;
  if (!res.ok) {
    throw new Error(`Failed to load place index (${res.status})`);
  }
  assertJsonResponse(res, 'Place index');
  const json = (await res.json()) as SiteIndexResponse;
  if (!json || !Array.isArray(json.sites) || json.count !== json.sites.length ||
      typeof json.schema_version !== 'string' || !Number.isFinite(json.walk_speed_mps) || json.walk_speed_mps <= 0 ||
      (path === 'catalog.json' && (!json.curves || typeof json.curves !== 'object' || Array.isArray(json.curves))) ||
      json.sites.some(site => !site || typeof site.id !== 'string' || !site.id ||
        typeof site.name !== 'string' || typeof site.short_name !== 'string' ||
        !Number.isFinite(site.lat) || !Number.isFinite(site.lon) || !Number.isFinite(site.indie_pct_10m))) {
    throw new Error('Place index is not a valid catalog');
  }
  return json;
}

/**
 * Loads `catalog.json` (places without reachability curves), or the full
 * `index.json` when the release has no catalog. Curves for a catalog are
 * loaded per collection with `fetchCurves`.
 */
export async function fetchSiteIndex(): Promise<SiteIndexResponse> {
  if (cachedIndex) return cachedIndex;
  if (inflightIndex) return inflightIndex;

  inflightIndex = readPlaceList('catalog.json')
    .then(async (catalog) => {
      const json = catalog ?? (await readPlaceList('index.json'))!;
      cachedIndex = json;
      return json;
    })
    .finally(() => {
      inflightIndex = null;
    });

  return inflightIndex;
}

/** Curve-file collections that are not loaded yet, optionally only those holding `siteIds`. */
export function pendingCurveCollections(siteIds?: Iterable<string>): string[] {
  const files = cachedIndex?.curves;
  if (!files) return [];
  let wanted: Set<string> | null = null;
  if (siteIds) {
    const ids = new Set(siteIds);
    wanted = new Set(cachedIndex!.sites.filter(s => ids.has(s.id)).map(s => String(s.collection ?? '')));
  }
  return Object.keys(files).filter(c => !loadedCurves.has(c) && (!wanted || wanted.has(c)));
}

function loadCurveFile(collection: string, digest: string): Promise<void> {
  const existing = inflightCurves.get(collection);
  if (existing) return existing;
  const req = fetch(`${DATA_BASE}/curves/${encodeURIComponent(collection)}.${encodeURIComponent(digest)}.json`)
    .then(async (res) => {
      if (!res.ok) throw new Error(`Failed to load measurements for ${collection} (${res.status})`);
      assertJsonResponse(res, 'Place measurements');
      const json = (await res.json()) as { collection?: unknown; sites?: unknown };
      if (!json || json.collection !== collection || !json.sites || typeof json.sites !== 'object' || Array.isArray(json.sites)) {
        throw new Error(`Measurements for ${collection} are invalid`);
      }
      const curves = json.sites as Record<string, Partial<SiteSummary>>;
      if (!cachedIndex || cachedIndex.curves?.[collection] !== digest) return;
      cachedIndex = {
        ...cachedIndex,
        sites: cachedIndex.sites.map(site => (curves[site.id] ? { ...site, ...curves[site.id] } : site)),
      };
      loadedCurves.add(collection);
    })
    .finally(() => {
      inflightCurves.delete(collection);
    });
  inflightCurves.set(collection, req);
  return req;
}

/** Loads and merges the given collections' curve files; resolves to the updated index. */
export async function fetchCurves(collections: Iterable<string>): Promise<SiteIndexResponse> {
  const files = cachedIndex?.curves ?? {};
  await Promise.all(
    [...new Set(collections)]
      .filter(c => files[c] && !loadedCurves.has(c))
      .map(c => loadCurveFile(c, files[c])),
  );
  return cachedIndex!;
}

export function getInitialCollections(): CollectionsManifest {
  return cachedCollections ?? EMPTY_COLLECTIONS;
}

/** Loads the published `collections.json`. */
export async function fetchCollections(
  baseUrl: string = DATA_BASE,
): Promise<CollectionsManifest> {
  if (cachedCollections && baseUrl === DATA_BASE) return cachedCollections;
  if (inflightCollections && baseUrl === DATA_BASE) return inflightCollections;

  const cleanBase = resolveDataBaseUrl(baseUrl);
  const req = fetch(`${cleanBase}/collections.json`)
    .then(async (res) => {
      if (!res.ok) {
        throw new Error(`Failed to load collections (${res.status})`);
      }
      assertJsonResponse(res, 'Collections');
      const json = (await res.json()) as Partial<CollectionsManifest>;
      if (!json || typeof json.schema_version !== 'string' || !Array.isArray(json.collections) || !json.collections.length || json.collections.some(col =>
        !col || typeof col.id !== 'string' || typeof col.name !== 'string' ||
        !Array.isArray(col.site_ids) || col.site_ids.some(id => typeof id !== 'string') ||
        (col.slices !== undefined && (!Array.isArray(col.slices) || col.slices.some(slice =>
          !slice || typeof slice.id !== 'string' || !Array.isArray(slice.site_ids) ||
          slice.site_ids.some(id => typeof id !== 'string')))))) {
        throw new Error('Collections file is not a valid manifest');
      }
      const resolved: CollectionsManifest = { ...json, schema_version: json.schema_version,
        collections: json.collections.map(col => ({ ...col, slices: col.slices ?? [] })) };
      if (baseUrl === DATA_BASE) cachedCollections = resolved;
      return resolved;
    })
    .finally(() => {
      if (baseUrl === DATA_BASE) inflightCollections = null;
    });

  if (baseUrl === DATA_BASE) inflightCollections = req;
  return req;
}

export function getInitialGroupMetrics(): NormalizedGroupMetrics {
  return cachedGroupMetrics ?? EMPTY_GROUP_METRICS;
}

/** Loads `metrics_groups.json`. If it can't be loaded, group metrics are unavailable. */
export async function fetchGroupMetrics(
  baseUrl: string = DATA_BASE,
): Promise<NormalizedGroupMetrics> {
  if (cachedGroupMetrics && baseUrl === DATA_BASE) return cachedGroupMetrics;
  if (inflightGroupMetrics && baseUrl === DATA_BASE) return inflightGroupMetrics;

  const cleanBase = resolveDataBaseUrl(baseUrl);
  const req = fetch(`${cleanBase}/metrics_groups.json`)
    .then(async (res) => {
      if (!isJsonResponse(res)) {
        return EMPTY_GROUP_METRICS;
      }
      const raw = await res.json();
      const merged = normalizeGroupMetricsPayload(raw, undefined, true);
      // Explicit zero cells still populate groups. No parsed cells is unavailable,
      // so a malformed/empty response cannot permanently poison the cache.
      if (!merged.populatedGroups.size) return EMPTY_GROUP_METRICS;
      if (baseUrl === DATA_BASE) cachedGroupMetrics = merged;
      return merged;
    })
    .catch(() => {
      return EMPTY_GROUP_METRICS;
    })
    .finally(() => {
      if (baseUrl === DATA_BASE) inflightGroupMetrics = null;
    });

  if (baseUrl === DATA_BASE) inflightGroupMetrics = req;
  return req;
}

export const IDLE_TYPE_METRICS: TypeMetricsState = { status: 'idle', bySite: {} };
const UNAVAILABLE_TYPE_METRICS: TypeMetricsState = {
  status: 'unavailable',
  bySite: {},
};

/**
 * Parses `metrics_types.json` (`{ schema_version, counting, types: { site: { "<code>": [b10, p10, b15, lunch] } } }`).
 * Returns null when the payload is not a primary-type per-type file, so callers can show the
 * numbers as unavailable instead of guessing.
 */
export function normalizeTypeMetricsPayload(raw: unknown): TypeMetricsState | null {
  if (!raw || typeof raw !== 'object') return null;
  const root = raw as Record<string, unknown>;
  if (root.counting !== undefined && root.counting !== 'primary_type') return null;
  const types = root.types;
  if (!types || typeof types !== 'object' || Array.isArray(types)) return null;

  const bySite: Record<string, Record<number, MetricTuple>> = {};
  for (const [rawSite, cells] of Object.entries(types as Record<string, unknown>)) {
    if (!cells || typeof cells !== 'object' || Array.isArray(cells)) continue;
    const siteCells: Record<number, MetricTuple> = {};
    for (const [rawCode, tuple] of Object.entries(cells as Record<string, unknown>)) {
      const code = Number(rawCode);
      if (
        !Number.isInteger(code) ||
        !Array.isArray(tuple) ||
        tuple.length < 4 ||
        !tuple.slice(0, 4).every((n) => typeof n === 'number' && Number.isFinite(n))
      ) {
        continue;
      }
      siteCells[code] = [tuple[0], tuple[1], tuple[2], tuple[3]];
    }
    bySite[rawSite.trim().toLowerCase()] = siteCells;
  }
  return { status: 'ready', bySite };
}

export function getInitialTypeMetrics(): TypeMetricsState {
  return cachedTypeMetrics ?? IDLE_TYPE_METRICS;
}

/**
 * Loads `${DATA_BASE}/metrics_types.json` (about 72 KB gzip) on first need. A missing or
 * malformed file resolves to the `unavailable` state (404-safe) rather than throwing; pass
 * `retry` to try again after an unavailable result.
 */
export async function fetchTypeMetrics(
  options: { baseUrl?: string; retry?: boolean } = {},
): Promise<TypeMetricsState> {
  const baseUrl = options.baseUrl ?? DATA_BASE;
  const isDefaultBase = baseUrl === DATA_BASE;
  if (isDefaultBase) {
    if (cachedTypeMetrics && (cachedTypeMetrics.status === 'ready' || !options.retry)) {
      return cachedTypeMetrics;
    }
    if (inflightTypeMetrics) return inflightTypeMetrics;
  }

  const cleanBase = resolveDataBaseUrl(baseUrl);
  const req = fetch(`${cleanBase}/metrics_types.json`)
    .then(async (res) => {
      if (!isJsonResponse(res)) return UNAVAILABLE_TYPE_METRICS;
      return normalizeTypeMetricsPayload(await res.json()) ?? UNAVAILABLE_TYPE_METRICS;
    })
    .catch(() => UNAVAILABLE_TYPE_METRICS)
    .then((state) => {
      if (isDefaultBase) cachedTypeMetrics = state;
      return state;
    })
    .finally(() => {
      if (isDefaultBase) inflightTypeMetrics = null;
    });

  if (isDefaultBase) inflightTypeMetrics = req;
  return req;
}

export function getCachedSite(siteId: string): IndexedSite | undefined {
  return siteCache.get(siteId.trim().toLowerCase());
}

function detectLoadedDomainsFromPois(pois: readonly PoiRecord[]): Set<string> {
  const domains = new Set<string>(['food']);
  for (const p of pois) {
    if (typeof p.t === 'number') {
      const code = Math.floor(p.t / 100);
      if (code === 2) domains.add('grocery');
      else if (code === 3) domains.add('health');
      else if (code === 4) domains.add('transit');
      else if (code === 5) domains.add('third_places');
      else if (code === 6) domains.add('fitness');
      else if (code === 7) domains.add('essentials');
    }
  }
  return domains;
}

async function fetchOrGetSplitGraph(
  normalizedId: string,
  summary: SiteSummary,
  baseUrl: string,
): Promise<IndexedSite> {
  const existing = siteCache.get(normalizedId);
  if (existing && existing.isSplitBundle) return existing;

  const inflight = inflightSplitGraphs.get(normalizedId);
  if (inflight) return inflight;

  const url = resolveSiteGraphUrl(baseUrl, normalizedId, summary.graph_hash);
  const req = fetch(url)
    .then(async (res) => {
      if (!res.ok) {
        throw new Error(
          `Failed to load campus street graph "${normalizedId}" (${res.status})`,
        );
      }
      assertJsonResponse(res, `Campus street graph "${normalizedId}"`);
      const rawGraph = (await res.json()) as RawSiteGraphBundle;
      const enrichedInitialPois = (rawGraph.pois ?? []).map(enrichPoiTaxonomy);
      const indexed = indexSiteGraph({
        ...rawGraph,
        pois: enrichedInitialPois,
      });
      indexed.isSplitBundle = true;
      indexed.loadedDomains =
        enrichedInitialPois.length > 0
          ? detectLoadedDomainsFromPois(enrichedInitialPois)
          : new Set<string>();
      siteCache.set(normalizedId, indexed);
      if (indexed.id && indexed.id !== normalizedId) {
        siteCache.set(indexed.id, indexed);
      }
      return indexed;
    })
    .finally(() => {
      inflightSplitGraphs.delete(normalizedId);
    });

  inflightSplitGraphs.set(normalizedId, req);
  return req;
}

async function fetchDomainShardPois(
  normalizedId: string,
  domain: TaxonomyDomainId,
  summary: SiteSummary,
  baseUrl: string,
): Promise<PoiRecord[]> {
  const key = `${normalizedId}:${domain}`;
  const inflight = inflightDomainShards.get(key);
  if (inflight) return inflight;

  const poiHash = summary.poi_hashes?.[domain] ?? null;
  const url = resolveSiteDomainPoisUrl(baseUrl, normalizedId, domain, poiHash);

  const req = fetch(url)
    .then(async (res) => {
      const label = `${domain} destinations for "${normalizedId}"`;
      if (!res.ok) throw new Error(`Failed to load ${label} (${res.status})`);
      assertJsonResponse(res, label);
      const payload = (await res.json()) as RawDomainPoisPayload;
      const rawPois = Array.isArray(payload)
        ? payload
        : Array.isArray(payload?.pois)
          ? payload.pois
          : null;
      if (!rawPois || (!Array.isArray(payload) && payload.domain != null && payload.domain !== domain)) {
        throw new Error(`Invalid destination data for ${label}`);
      }
      const domDef = getDomainById(domain);
      const fallbackCode = domDef ? domDef.codeRange[0] + 1 : 101;
      return rawPois.map((p) => {
        if (typeof p.t === 'number') return enrichPoiTaxonomy(p);
        if (domain === 'food') return enrichPoiTaxonomy(p);
        return enrichPoiTaxonomy({ ...p, t: fallbackCode });
      });
    })
    .finally(() => {
      inflightDomainShards.delete(key);
    });

  inflightDomainShards.set(key, req);
  return req;
}

/**
 * Fetches a campus bundle (either v2.1 monolithic `sites/<id>.<hash>.json` or v3.0 split
 * `graph.<graph_hash>.json` + lazy `pois.<domain>.<poi_hash>.json` shards needed by `lens`).
 *
 * On v3.0 split bundles, switching `lens` from e.g. `food` to `grocery.supermarket` fetches ONLY
 * `pois.grocery.<hash>.json` and merges it onto the cached `IndexedSite` without re-downloading
 * or re-indexing `graph.json`.
 */
export async function fetchSiteBundle(
  siteId: string,
  lens: string = 'food',
  options?: { summary?: SiteSummary; baseUrl?: string },
): Promise<IndexedSite> {
  const normalized = siteId.trim().toLowerCase();
  const baseUrl = options?.baseUrl ?? DATA_BASE;
  const summary = options?.summary ?? findSummaryForSite(normalized);
  const requiredDomains = getRequiredDomainsForLens(lens);

  // Schema v3.0 Split Bundle Path (`graph_hash` present)
  if (summary?.graph_hash) {
    // The publisher omits empty nonfood shards and records [0, 0].
    const uncovered = requiredDomains.filter(d => getDomainCoverage(summary, d) === 'unavailable');
    if (uncovered.length) throw new Error(`Destination data unavailable for "${normalized}": ${uncovered.join(', ')}`);
    const baseSite = await fetchOrGetSplitGraph(normalized, summary, baseUrl);
    const currentLoaded = baseSite.loadedDomains ?? new Set<string>();
    const missing = requiredDomains.filter((d) => !currentLoaded.has(d));

    if (missing.length === 0) {
      return siteCache.get(normalized) ?? baseSite;
    }

    const shards = await Promise.all(
      missing.map((dom) =>
        getDomainCoverage(summary, dom) === 'zero'
          ? Promise.resolve([])
          : fetchDomainShardPois(normalized, dom, summary, baseUrl),
      ),
    );

    // Re-read latest cached site in case concurrent domain loads completed
    const latest = siteCache.get(normalized) ?? baseSite;
    const nextLoaded = new Set<string>(latest.loadedDomains ?? []);
    const seenIds = new Set<string>(latest.pois.map((p) => p.id));
    const mergedPois = [...latest.pois];

    for (let i = 0; i < missing.length; i++) {
      nextLoaded.add(missing[i]);
      for (const poi of shards[i]) {
        if (!seenIds.has(poi.id)) {
          seenIds.add(poi.id);
          mergedPois.push(poi);
        }
      }
    }

    // Shallow-clone IndexedSite so React sees the updated `pois` reference while sharing all CSR TypedArrays!
    const updatedSite: IndexedSite = {
      ...latest,
      pois: mergedPois,
      loadedDomains: nextLoaded,
      isSplitBundle: true,
    };
    siteCache.set(normalized, updatedSite);
    if (updatedSite.id && updatedSite.id !== normalized) {
      siteCache.set(updatedSite.id, updatedSite);
    }
    return updatedSite;
  }

  // Schema v2.1 Monolithic Bundle Path
  // Check each caller's lens even when the underlying bundle request is shared.
  const requireLegacyCoverage = (loaded: IndexedSite): IndexedSite => {
    const covered = new Set(loaded.loadedDomains ?? ['food']);
    for (const { domain } of TAXONOMY_DOMAINS) {
      if (covered.has(domain)) continue;
      const curves = [summary?.domain_curves_border?.[domain], summary?.domain_curves_point?.[domain]]
        .filter(curve => curve !== undefined);
      // Explicit published zero curves establish coverage; absent curves or
      // positive curves without corresponding POIs cannot establish a zero.
      if (curves.length && curves.every(curve => Array.isArray(curve) &&
          curve.length === 26 && Array.from(curve).every(n => n === 0))) covered.add(domain);
    }
    const uncovered = requiredDomains.filter(domain => !covered.has(domain));
    if (uncovered.length) throw new Error(`Destination data unavailable for "${normalized}" in this legacy bundle: ${uncovered.join(', ')}`);
    return covered.size === loaded.loadedDomains?.size ? loaded : { ...loaded, loadedDomains: covered };
  };
  const existing = siteCache.get(normalized);
  if (existing) return requireLegacyCoverage(existing);

  const inflight = inflightMonolithicSites.get(normalized);
  if (inflight) return requireLegacyCoverage(await inflight);

  const url = resolveSiteBundleUrl(baseUrl, normalized, summary);

  const req = fetch(url)
    .then(async (res) => {
      if (!res.ok) {
        const aliasHint = LEGACY_SITE_ALIASES[normalized];
        throw new Error(
          aliasHint
            ? `Failed to load campus bundle "${normalized}" (${res.status}; renamed to "${aliasHint}")`
            : `Failed to load campus bundle "${normalized}" (${res.status})`,
        );
      }
      assertJsonResponse(res, `Campus bundle "${normalized}"`);
      const raw = (await res.json()) as RawSiteBundle;
      if (!Array.isArray(raw.pois)) throw new Error(`Invalid destination data for "${normalized}"`);
      const enrichedPois = raw.pois.map(enrichPoiTaxonomy);
      const indexed = indexSiteGraph({ ...raw, pois: enrichedPois });
      indexed.isSplitBundle = false;
      indexed.loadedDomains = detectLoadedDomainsFromPois(enrichedPois);
      siteCache.set(normalized, indexed);
      if (indexed.id && indexed.id !== normalized) {
        siteCache.set(indexed.id, indexed);
      }
      return indexed;
    })
    .finally(() => {
      inflightMonolithicSites.delete(normalized);
    });

  inflightMonolithicSites.set(normalized, req);
  return requireLegacyCoverage(await req);
}
