import { sanitizeRequirements, sanitizeCustomColumns, type Requirement, type CustomMetricColumn } from './analyticalWorkspace';
import { lowerIsBetter, measurementQuery, parseMeasurement } from './metricEngine';
import { normalizeSliceId } from './collections';
import { lensToLegacyCatMode, normalizeLens } from './taxonomy';
import type {
  AppView,
  CategoryMode,
  CohortFilter,
  CollectionId,
  OwnershipMode,
  ScaleMode,
  SourceFilter,
} from '../types/data';
import type {
  RankingsSortColumn,
  RankingsHorizon,
  ScatterXMetric,
  ScatterYMetric,
  UsMapMetric,
} from './metrics';

export interface UrlAppState {
  view: AppView;
  collection: CollectionId;
  slice: string;
  lens: string;
  siteId: string;
  originId: string;
  walkMins: number;
  catMode: CategoryMode;
  ownershipMode: OwnershipMode;
  srcFilter: SourceFilter;
  lunchMode: boolean;
  breakMins: number;
  dwellMins: number;
  showCircle: boolean;
  /** Explorer's Insights panel is open. */
  insights: boolean;
  compareIds: string[];
  compareOriginMode: 'border' | 'point';
  compareScale: ScaleMode;
  compareMode: 'curves' | 'maps';
  compareWalkMins: number;
  rankingsCohort: CohortFilter;
  rankingsState: string;
  rankingsStudio: 'map' | 'scatter';
  rankingsLayout: 'auto' | 'split' | 'table' | 'visual';
  rankingsSelectedSite: string | null;
  rankingsQuery: string;
  rankingsMapMetric: UsMapMetric;
  rankingsX: ScatterXMetric;
  rankingsY: ScatterYMetric;
  rankingsScale: ScaleMode;
  rankingsSort: RankingsSortColumn;
  rankingsSortAsc: boolean;
  rankingsLunchBell: boolean;
  rankingsHorizon: RankingsHorizon;
  rankingsRequirements: Requirement[];
  rankingsCustomColumns: CustomMetricColumn[];
  rankingsRequirementFilter: 'all' | 'pass' | 'fail' | 'unavailable';
}

/**
 * Bidirectional slug aliases between Wave-2 legacy placeholder IDs and canonical school slugs.
 * Allows shared URLs using either slug to resolve cleanly both before and after R2 bundle renames.
 */
export const LEGACY_SITE_ALIASES: Readonly<Record<string, string>> = {
  valparaiso: 'drake',
  catholic_seton: 'belmont',
  pacific_lu: 'butler',
  utk_chatt: 'wvu',
};

const REVERSE_SITE_ALIASES: Readonly<Record<string, string>> =
  Object.fromEntries(
    Object.entries(LEGACY_SITE_ALIASES).map(([k, v]) => [v, k]),
  );

export function resolveAvailableSiteId(
  rawId: string,
  availableIds: ReadonlySet<string>,
): string {
  const id = rawId.trim().toLowerCase();
  if (availableIds.size === 0 || availableIds.has(id)) return id;
  const fwd = LEGACY_SITE_ALIASES[id];
  if (fwd && availableIds.has(fwd)) return fwd;
  const rev = REVERSE_SITE_ALIASES[id];
  if (rev && availableIds.has(rev)) return rev;
  return id;
}

export function formatCustomOriginId(lat: number, lon: number): string {
  return `custom:${lat.toFixed(5)},${lon.toFixed(5)}`;
}

export function parseCustomOriginCoords(
  originId: string,
): { lat: number; lon: number } | null {
  if (!originId.startsWith('custom:')) return null;
  const parts = originId.slice(7).split(',');
  if (parts.length !== 2) return null;
  const lat = Number(parts[0]);
  const lon = Number(parts[1]);
  if (
    !Number.isFinite(lat) ||
    !Number.isFinite(lon) ||
    lat < -90 ||
    lat > 90 ||
    lon < -180 ||
    lon > 180
  ) {
    return null;
  }
  return { lat, lon };
}

export const MAX_COMPARE_SITES = 4;
export const DEFAULT_COMPARE_IDS: string[] = [];

/** Preserve selection order and never replace a selected site to make room. */
export function toggleCompareSelection(ids: string[], siteId: string): string[] {
  if (ids.includes(siteId)) return ids.filter((id) => id !== siteId);
  if (ids.length >= MAX_COMPARE_SITES) return ids;
  return [...ids, siteId];
}

export const DEFAULT_APP_STATE: UrlAppState = {
  view: 'map',
  collection: 'universities',
  slice: 'all',
  lens: 'food',
  siteId: 'uc_berkeley',
  originId: 'point:sather_gate',
  walkMins: 10,
  catMode: 'broad',
  ownershipMode: 'all',
  srcFilter: 'all',
  lunchMode: false,
  breakMins: 40,
  dwellMins: 15,
  showCircle: false,
  insights: false,
  compareIds: DEFAULT_COMPARE_IDS,
  compareOriginMode: 'border',
  compareScale: 'linear',
  compareMode: 'curves',
  compareWalkMins: 10,
  rankingsCohort: 'all',
  rankingsState: 'ALL',
  rankingsStudio: 'map',
  rankingsLayout: 'auto',
  rankingsSelectedSite: null,
  rankingsQuery: '',
  rankingsMapMetric: 'border_10m_broad',
  rankingsX: 'point_10m_broad',
  rankingsY: 'border_10m_broad',
  rankingsScale: 'linear',
  rankingsSort: 'border_10m_broad',
  rankingsSortAsc: false,
  rankingsLunchBell: false,
  rankingsHorizon: 'border_10m',
  rankingsRequirements: [],
  rankingsCustomColumns: [],
  rankingsRequirementFilter: 'all',
};

const VALID_VIEWS = new Set<AppView>(['map', 'rankings', 'compare']);
/** Collections are data (`collections.json`), so any slug is a valid collection id. */
const COLLECTION_SLUG_RE = /^[a-z0-9_]+$/;
const VALID_CATS = new Set<CategoryMode>(['broad', 'strict', 'sweet']);
const VALID_OWNS = new Set<OwnershipMode>(['all', 'indie', 'chain']);
const VALID_SRCS = new Set<SourceFilter>([
  'all',
  'osm',
  'overture',
  'foursquare',
  'alltheplaces',
  'gov',
]);
const VALID_COHORTS = new Set<CohortFilter>([
  'all',
  'uc',
  'top50',
  'top200',
  'public',
  'private',
  'hs',
]);
const VALID_MAP_METRICS = new Set<UsMapMetric>([
  'boundary_10m',
  'border_10m_broad',
  'border_10m_strict',
  'point_10m_broad',
  'point_10m_strict',
  'eats_per_1k',
  'indie_pct_10m',
  'bubble_ratio',
  'border_barrier_lost',
]);
const VALID_SCATTER_X = new Set<ScatterXMetric>([
  'boundary_10m',
  'usnews_rank',
  'ug_enrollment',
  'point_10m_broad',
  'point_10m_strict',
  'indie_pct_10m',
]);
const VALID_SCATTER_Y = new Set<ScatterYMetric>([
  'boundary_10m',
  'border_10m_broad',
  'border_10m_strict',
  'point_10m_broad',
  'point_10m_strict',
  'eats_per_1k',
  'indie_pct_10m',
  'border_barrier_lost',
]);
const VALID_SORT_COLS = new Set<RankingsSortColumn>([
  'boundary_10m',
  'border_10m_broad',
  'border_10m_strict',
  'point_10m_broad',
  'bubble_ratio',
  'eats_per_1k',
  'indie_pct_10m',
  'border_15m_broad',
  'usnews_rank',
  'name',
  'state',
]);

function sliceToLegacyCohort(
  collection: CollectionId,
  slice: string,
): CohortFilter {
  if (collection === 'hs_bay_area') return 'hs';
  if (slice === 'uc_system' || slice === 'uc') return 'uc';
  if (
    slice === 'top50' ||
    slice === 'top200' ||
    slice === 'public' ||
    slice === 'private'
  ) {
    return slice;
  }
  return 'all';
}

export function parseUrlState(search: string): UrlAppState {
  const params = new URLSearchParams(search);
  const rawView = params.get('view') as AppView | null;
  const view: AppView = rawView && VALID_VIEWS.has(rawView) ? rawView : 'map';

  // Collection & Slice (with 100% legacy `?cohort=` back-compat)
  const rawCol = params.get('col')?.trim().toLowerCase() as CollectionId | undefined;
  const rawSlice = params.get('slice');
  const rawCohort = params.get('cohort')?.trim().toLowerCase() as CohortFilter | undefined;

  let collection: CollectionId =
    rawCol && COLLECTION_SLUG_RE.test(rawCol) ? rawCol : 'universities';
  let slice = rawSlice ? normalizeSliceId(rawSlice) : 'all';

  if (!rawCol && rawCohort === 'hs') {
    collection = 'hs_bay_area';
  }
  if (!rawSlice && rawCohort && VALID_COHORTS.has(rawCohort)) {
    if (rawCohort === 'uc') {
      slice = 'uc_system';
    } else if (rawCohort !== 'hs' && rawCohort !== 'all') {
      slice = rawCohort;
    }
  }

  const rankingsCohort = sliceToLegacyCohort(collection, slice);

  // Lens: comma-separated dotted tokens, e.g. `food`, `food.boba`, `food.meals.ramen_noodles,food.meals.pho`
  // (with 100% legacy `?cat=` / `?ccat=` / `food.drinks_sweet` back-compat; see `normalizeLens`)
  const rawLens = params.get('lens');
  const rawCat = params.get('cat') as CategoryMode | null;
  const rawCcat = params.get('ccat');

  let lens = 'food';
  if (rawLens) {
    lens = normalizeLens(rawLens);
  } else if (rawCat && VALID_CATS.has(rawCat)) {
    lens = normalizeLens(rawCat);
  } else if (rawCcat === 'strict') {
    lens = 'food.meals';
  }
  const catMode: CategoryMode = lensToLegacyCatMode(lens);

  const siteId = (params.get('site') || DEFAULT_APP_STATE.siteId)
    .trim()
    .toLowerCase();
  const originId =
    params.get('origin') ??
    (siteId === 'uc_berkeley' ? 'point:sather_gate' : '');

  const parsedMins = Number(params.get('mins'));
  const walkMins =
    Number.isFinite(parsedMins) && parsedMins >= 1 && parsedMins <= 25
      ? Math.round(parsedMins * 10) / 10
      : DEFAULT_APP_STATE.walkMins;

  const rawOwn = params.get('own') as OwnershipMode | null;
  const ownershipMode: OwnershipMode =
    rawOwn && VALID_OWNS.has(rawOwn) ? rawOwn : DEFAULT_APP_STATE.ownershipMode;

  const rawSrc = params.get('src') as SourceFilter | null;
  const srcFilter: SourceFilter =
    rawSrc && VALID_SRCS.has(rawSrc) ? rawSrc : DEFAULT_APP_STATE.srcFilter;

  const lunchParam = params.get('lunch') === '1';
  const lunchMode = (view === 'map' && lunchParam) || params.get('mlunch') === '1';
  const rankingsLunchBell = (view === 'rankings' && lunchParam) || params.get('rlunch') === '1';
  const rawHorizon = params.get('rhorizon');
  const parsedHorizon = parseMeasurement(rawHorizon);
  const rankingsHorizon: RankingsHorizon = parsedHorizon && parsedHorizon !== 'lunch_bell' ? parsedHorizon : 'border_10m';

  const parsedBreak = Number(params.get('break'));
  const breakMins =
    Number.isFinite(parsedBreak) && parsedBreak >= 10 && parsedBreak <= 120
      ? Math.round(parsedBreak)
      : DEFAULT_APP_STATE.breakMins;

  const parsedDwell = Number(params.get('dwell'));
  const dwellMins =
    params.has('dwell') && Number.isFinite(parsedDwell) && parsedDwell >= 0 && parsedDwell <= 90
      ? Math.round(parsedDwell)
      : DEFAULT_APP_STATE.dwellMins;

  const showCircle = params.get('moat') === '1';
  const insights = params.get('insights') === '1';

  const rawCompare = params.get('compare');
  const compareIds = rawCompare
    ? Array.from(
        new Set(
          rawCompare
            .split(',')
            .map((s) => s.trim().toLowerCase())
            .filter(Boolean),
        ),
      ).slice(0, MAX_COMPARE_SITES)
    : DEFAULT_COMPARE_IDS;

  const compareOriginMode =
    params.get('corigin') === 'point' ? 'point' : 'border';
  const compareScale: ScaleMode =
    params.get('cscale') === 'log' ? 'log' : 'linear';
  const compareMode: 'curves' | 'maps' =
    params.get('cview') === 'maps' ? 'maps' : 'curves';
  const parsedCompareMins = Number(params.get('cmins'));
  const compareWalkMins =
    Number.isFinite(parsedCompareMins) && parsedCompareMins >= 1 && parsedCompareMins <= 25
      ? Math.round(parsedCompareMins * 10) / 10
      : DEFAULT_APP_STATE.compareWalkMins;

  const rawState = (params.get('state') || 'ALL').trim().toUpperCase();
  const rankingsState = /^[A-Z]{2,3}$/.test(rawState) ? rawState : 'ALL';

  const rankingsStudio: 'map' | 'scatter' =
    params.get('studio') === 'scatter' ? 'scatter' : 'map';

  const rawLayout = params.get('rlayout');
  const rankingsLayout = rawLayout === 'split' || rawLayout === 'table' || rawLayout === 'visual'
    ? rawLayout : 'auto';
  const rawSelected = params.get('rsel')?.trim().toLowerCase();
  const rankingsSelectedSite = rawSelected && /^[a-z0-9_-]+$/.test(rawSelected)
    ? rawSelected : null;
  const rankingsQuery = (params.get('rq') ?? '').slice(0, 200);

  const rawMapMetric = params.get('mmetric') as UsMapMetric | null;
  const rankingsMapMetric: UsMapMetric =
    rawMapMetric && VALID_MAP_METRICS.has(rawMapMetric)
      ? rawMapMetric
      : DEFAULT_APP_STATE.rankingsMapMetric;

  const rawRx = params.get('rx') as ScatterXMetric | null;
  const rankingsX: ScatterXMetric =
    rawRx && VALID_SCATTER_X.has(rawRx) ? rawRx
      : rankingsHorizon === 'point_10m' && !rankingsLunchBell ? 'boundary_10m'
      : DEFAULT_APP_STATE.rankingsX;

  const rawRy = params.get('ry') as ScatterYMetric | null;
  const rankingsY: ScatterYMetric =
    rawRy && VALID_SCATTER_Y.has(rawRy) ? rawRy : DEFAULT_APP_STATE.rankingsY;

  const rankingsScale: ScaleMode =
    params.get('rscale') === 'log' ? 'log' : 'linear';

  const jsonParam = (key: string): unknown => {
    const raw = params.get(key);
    if (!raw || raw.length > 16000) return null;
    try { return JSON.parse(raw); } catch { return null; }
  };
  const rankingsRequirements = sanitizeRequirements(jsonParam('rreq'));
  const rankingsCustomColumns = sanitizeCustomColumns(jsonParam('rcols'));
  const rawRequirementFilter = params.get('rfilter');
  const rankingsRequirementFilter = rankingsRequirements.length && (rawRequirementFilter === 'pass' || rawRequirementFilter === 'fail' || rawRequirementFilter === 'unavailable') ? rawRequirementFilter : 'all';
  const rawSort = params.get('sort') as RankingsSortColumn | null;
  const rankingsSort: RankingsSortColumn =
    rawSort && (VALID_SORT_COLS.has(rawSort) || rankingsCustomColumns.some(c => `custom:${c.id}` === rawSort))
      ? rawSort
      : DEFAULT_APP_STATE.rankingsSort;

  const rankingsSortAsc = params.has('asc') ? params.get('asc') === '1' : rankingsSort === 'border_10m_broad' && lowerIsBetter(measurementQuery(lens, rankingsHorizon));

  return {
    view,
    collection,
    slice,
    lens,
    siteId,
    originId,
    walkMins,
    catMode,
    ownershipMode,
    srcFilter,
    lunchMode,
    breakMins,
    dwellMins,
    showCircle,
    insights,
    compareIds,
    compareOriginMode,
    compareScale,
    compareMode,
    compareWalkMins,
    rankingsCohort,
    rankingsState,
    rankingsStudio,
    rankingsLayout,
    rankingsSelectedSite,
    rankingsQuery,
    rankingsMapMetric,
    rankingsX,
    rankingsY,
    rankingsScale,
    rankingsSort,
    rankingsSortAsc,
    rankingsLunchBell,
    rankingsHorizon,
    rankingsRequirements,
    rankingsCustomColumns,
    rankingsRequirementFilter,
  };
}

export function buildUrlSearch(state: UrlAppState): string {
  const params = new URLSearchParams();
  params.set('view', state.view);

  if (state.collection !== 'universities') {
    params.set('col', state.collection);
  }
  const cleanSlice = normalizeSliceId(state.slice);
  if (cleanSlice !== 'all') {
    params.set('slice', cleanSlice);
  }

  const cleanLens = normalizeLens(state.lens);
  if (cleanLens !== 'food') {
    params.set('lens', cleanLens);
  }

  // Keep inactive view settings in the URL when non-default so refresh, shared
  // links and Back/Forward don't discard the context of another workspace.
  if (state.view === 'map' || state.siteId !== DEFAULT_APP_STATE.siteId) {
    params.set('site', state.siteId);
  }
  const defaultOrigin = state.siteId === DEFAULT_APP_STATE.siteId
    ? DEFAULT_APP_STATE.originId : '';
  if ((state.view === 'map' && state.originId) || state.originId !== defaultOrigin) {
    params.set('origin', state.originId);
  }
  if (state.view === 'map' || state.walkMins !== DEFAULT_APP_STATE.walkMins) {
    params.set('mins', String(state.walkMins));
  }
  if (state.ownershipMode !== 'all') params.set('own', state.ownershipMode);
  if (state.srcFilter !== 'all') params.set('src', state.srcFilter);
  if (state.lunchMode) params.set(state.view === 'map' ? 'lunch' : 'mlunch', '1');
  if (state.lunchMode || state.breakMins !== DEFAULT_APP_STATE.breakMins) {
    params.set('break', String(state.breakMins));
  }
  if (state.lunchMode || state.dwellMins !== DEFAULT_APP_STATE.dwellMins) {
    params.set('dwell', String(state.dwellMins));
  }
  if (state.showCircle) params.set('moat', '1');
  if (state.insights && state.view === 'map') params.set('insights', '1');
  if (state.view === 'compare') {
    params.set('compare', state.compareIds.join(','));
  }
  if (state.compareOriginMode !== 'border') {
    params.set('corigin', state.compareOriginMode);
  }
  if (state.compareScale !== 'linear') {
    params.set('cscale', state.compareScale);
  }
  if (state.compareMode !== DEFAULT_APP_STATE.compareMode) {
    params.set('cview', state.compareMode);
  }
  if (state.compareWalkMins !== DEFAULT_APP_STATE.compareWalkMins) {
    params.set('cmins', String(state.compareWalkMins));
  }
  if (state.rankingsState !== 'ALL') {
    params.set('state', state.rankingsState);
  }
  if (state.rankingsStudio !== 'map') {
    params.set('studio', state.rankingsStudio);
  }
  if (state.rankingsLayout !== 'auto') params.set('rlayout', state.rankingsLayout);
  if (state.rankingsSelectedSite) params.set('rsel', state.rankingsSelectedSite);
  if (state.rankingsQuery) params.set('rq', state.rankingsQuery);
  if (state.rankingsMapMetric !== DEFAULT_APP_STATE.rankingsMapMetric) {
    params.set('mmetric', state.rankingsMapMetric);
  }
  if (state.rankingsX !== DEFAULT_APP_STATE.rankingsX ||
      (state.rankingsHorizon === 'point_10m' && !state.rankingsLunchBell)) {
    params.set('rx', state.rankingsX);
  }
  if (state.rankingsY !== DEFAULT_APP_STATE.rankingsY) {
    params.set('ry', state.rankingsY);
  }
  if (state.rankingsScale !== 'linear') {
    params.set('rscale', state.rankingsScale);
  }
  if (state.rankingsSort !== DEFAULT_APP_STATE.rankingsSort) {
    params.set('sort', state.rankingsSort);
  }
  if (state.rankingsSortAsc || (state.rankingsSort === 'border_10m_broad' && lowerIsBetter(measurementQuery(state.lens, state.rankingsHorizon)))) {
    params.set('asc', state.rankingsSortAsc ? '1' : '0');
  }
  if (state.rankingsLunchBell) {
    params.set(state.view === 'rankings' ? 'lunch' : 'rlunch', '1');
  }
  if (state.rankingsRequirements.length) params.set('rreq', JSON.stringify(state.rankingsRequirements));
  if (state.rankingsCustomColumns.length) params.set('rcols', JSON.stringify(state.rankingsCustomColumns));
  if (state.rankingsRequirements.length && state.rankingsRequirementFilter !== 'all') params.set('rfilter', state.rankingsRequirementFilter);
  if (state.rankingsHorizon !== DEFAULT_APP_STATE.rankingsHorizon) {
    params.set('rhorizon', state.rankingsHorizon);
  }

  if (
    state.view !== 'compare' &&
    state.compareIds.join(',') !== DEFAULT_COMPARE_IDS.join(',')
  ) {
    params.set('compare', state.compareIds.join(','));
  }

  // Commas are legal in query strings; keep `lens=a,b` and `compare=a,b` readable.
  return `?${params.toString().replace(/%2C/gi, ',')}`;
}
