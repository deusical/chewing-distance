import { evaluateMetric, measurementQuery, queryLabel, formatQueryValue, metricUnit, type MetricQuery, type MetricResult, type PrimaryMeasurement, type DynamicMeasurement } from './metricEngine';
import { getDomainCoverage, hasPublishedDomains } from './domainCoverage';
export type { PrimaryMeasurement } from './metricEngine';
import {
  ALL_LENS_TOKEN,
  getDomainById,
  getRequiredDomainsForLens,
  getTypeByPath,
  lensTokens,
  normalizeLens,
  TAXONOMY_DOMAINS,
} from './taxonomy';
import type {
  CohortFilter,
  MetricCountOrEntry,
  NormalizedGroupMetrics,
  ScaleMode,
  SiteSummary,
  TaxonomyDomainId,
  ThemeMode,
} from '../types/data';

/**
 * Validated 4-slot categorical palette (passed validate_palette.js in both light & dark modes:
 * Light on #ffffff: #2a78d6, #eb6834, #199e70, #6250d6
 * Dark  on #161922: #3987e5, #d95926, #199e70, #9085e9
 * Note: first 3 slots also pass --pairs all in both modes for scatter plots).
 */
export const COMPARE_SLOTS_DARK = ['#3987e5', '#d95926', '#199e70', '#9085e9'] as const;
export const COMPARE_SLOTS_LIGHT = ['#2a78d6', '#eb6834', '#199e70', '#6250d6'] as const;

export function getCompareSlotColor(slotIdx: number, theme: ThemeMode): string {
  const arr = theme === 'dark' ? COMPARE_SLOTS_DARK : COMPARE_SLOTS_LIGHT;
  return arr[slotIdx % arr.length];
}

export function getControlSlotColor(
  control: string | null | undefined,
  theme: ThemeMode,
): string {
  const slots = theme === 'dark' ? COMPARE_SLOTS_DARK : COMPARE_SLOTS_LIGHT;
  if (control === 'Private') return slots[1];
  if (control === 'High School') return slots[2];
  return slots[0]; // Public default
}

/**
 * Single-hue blue sequential ramp (from dataviz/references/palette.md)
 * light -> dark in light mode, deeper -> brighter luminous blue in dark mode.
 */
const SEQ_LIGHT = ['#9ec5f4', '#6da7ec', '#3987e5', '#256abf', '#184f95', '#0d366b'];
const SEQ_DARK = ['#184f95', '#256abf', '#2a78d6', '#5598e7', '#86b6ef', '#cde2fb'];

export function getSequentialColor(t01: number, theme: ThemeMode): string {
  const clamped = Math.max(0, Math.min(1, t01));
  const ramp = theme === 'dark' ? SEQ_DARK : SEQ_LIGHT;
  const idx = Math.min(ramp.length - 1, Math.floor(clamped * ramp.length));
  return ramp[idx];
}

export function getSequentialRamp(theme: ThemeMode): string[] {
  return theme === 'dark' ? SEQ_DARK : SEQ_LIGHT;
}

export type MetricHorizon =
  | 'border_10m'
  | 'point_10m'
  | 'border_15m'
  | 'lunch_bell';

/** The shared exact horizons available for every lens, including leaf types. */
export type RankingsHorizon = Exclude<MetricHorizon, 'lunch_bell'> | DynamicMeasurement;

export const RANKINGS_HORIZONS: readonly RankingsHorizon[] = [
  'border_10m', 'border_15m', 'point_10m',
];

export function measurementLabel(horizon: PrimaryMeasurement): string {
  switch (horizon) {
    case 'border_10m': return '10 min boundary';
    case 'border_15m': return '15 min boundary';
    case 'point_10m': return '10 min main point';
    case 'lunch_bell': return '12.5 min lunch walk';
    default: return queryLabel(measurementQuery('food', horizon));
  }
}

/** A concise visual label; the full measurementLabel retains the evaluation limit. */
export function compactMeasurementLabel(horizon: PrimaryMeasurement): string {
  const q = measurementQuery('food', horizon);
  const origin = q.origin === 'point' ? 'main point' : 'boundary';
  if (q.measure === 'nearest') return `Nearest place · ${origin}`;
  if (q.measure === 'time_to_count') return `Time to ${q.count ?? 10} · ${origin}`;
  return measurementLabel(horizon);
}

export function rankingsExplorerMeasurement(horizon: PrimaryMeasurement, resolvedValue?: number | null): {
  originId: string; walkMins: number; lunchMode: boolean;
} {
  const q = measurementQuery('food', horizon);
  return {
    originId: q.origin === 'point' && q.measure !== 'ratio' ? 'point:__first__' : 'border:__first__',
    walkMins: Math.max(1, (q.measure === 'nearest' || q.measure === 'time_to_count') ? resolvedValue ?? q.minutes : q.minutes),
    lunchMode: horizon === 'lunch_bell',
  };
}

function readEntryHorizon(
  entry: MetricCountOrEntry | undefined,
  horizon: MetricHorizon,
): number | null {
  if (entry == null) return null;
  if (typeof entry === 'number') {
    return horizon === 'border_10m' ? entry : null;
  }
  if (Array.isArray(entry)) {
    switch (horizon) {
      case 'border_10m':
        return typeof entry[0] === 'number' ? entry[0] : null;
      case 'point_10m':
        return typeof entry[1] === 'number' ? entry[1] : null;
      case 'border_15m':
        return typeof entry[2] === 'number' ? entry[2] : null;
      case 'lunch_bell':
        return typeof entry[3] === 'number' ? entry[3] : null;
    }
  }
  switch (horizon) {
    case 'border_10m':
      return entry.border_10m ?? entry.border ?? entry.count ?? null;
    case 'point_10m':
      return entry.point_10m ?? entry.point ?? entry.center ?? null;
    case 'border_15m':
      return entry.border_15m ?? null;
    case 'lunch_bell':
      return entry.lunch_bell ?? entry.border_10m ?? entry.border ?? null;
  }
}

const SWEET_GROUP_TOKENS = ['food.coffee', 'food.boba', 'food.sweet'];

const HORIZON_INDEX: Record<MetricHorizon, 0 | 1 | 2 | 3> = {
  border_10m: 0,
  point_10m: 1,
  border_15m: 2,
  lunch_bell: 3,
};

export type LensDataStatus = 'ready' | 'loading' | 'unavailable';

/** True when `lens` contains a leaf type, whose national numbers live in `metrics_types.json`. */
export function lensNeedsTypeMetrics(lens: string): boolean {
  return lensTokens(lens).some((t) => getTypeByPath(t) !== undefined);
}

/**
 * Whether national numbers can be computed for `lens`. Domains and groups always can (index
 * and `metrics_groups.json`); selections containing leaf types need `metrics_types.json`.
 */
export function getLensDataStatus(
  lens: string,
  groupMetrics?: NormalizedGroupMetrics | null,
): LensDataStatus {
  if (!lensNeedsTypeMetrics(lens)) return 'ready';
  const status = groupMetrics?.typeMetrics?.status;
  if (status === 'ready') return 'ready';
  return status === 'unavailable' ? 'unavailable' : 'loading';
}

function readTypeCount(
  site: SiteSummary,
  code: number,
  horizon: MetricHorizon,
  groupMetrics?: NormalizedGroupMetrics | null,
): number {
  const cells = groupMetrics?.typeMetrics?.bySite[site.id.toLowerCase()];
  return cells?.[code]?.[HORIZON_INDEX[horizon]] ?? 0;
}

/** Food & Drink from the v2.1 index columns (`border_10m_broad` etc.). */
function readLegacyFoodColumns(site: SiteSummary, horizon: MetricHorizon): number {
  switch (horizon) {
    case 'border_10m':
      return site.border_10m_broad;
    case 'point_10m':
      return site.point_10m_broad;
    case 'border_15m':
      return site.border_15m_broad;
    case 'lunch_bell':
      return (
        site.lunch_bell_broad ??
        site.curve_border_broad_0_25?.[12] ??
        site.border_10m_broad
      );
  }
}

function sumDomainLunchFromGroups(
  site: SiteSummary,
  domain: TaxonomyDomainId,
  groupMetrics?: NormalizedGroupMetrics | null,
): number | null {
  const domDef = getDomainById(domain);
  const recs = groupMetrics?.bySite[site.id];
  if (!domDef || !recs) return null;
  let sum = 0;
  for (const grp of domDef.groups) {
    const lunch = recs[grp.path]?.lunch_bell;
    if (lunch == null) return null;
    sum += lunch;
  }
  return sum;
}

function readDomainCount(
  site: SiteSummary,
  domain: TaxonomyDomainId,
  horizon: MetricHorizon,
  groupMetrics?: NormalizedGroupMetrics | null,
): number {
  // The 12.5 min lunch horizon is exact in the group and type files; the index only has whole
  // minute curves. Summing the groups keeps a domain consistent with unions of its types.
  if (horizon === 'lunch_bell') {
    const exact = sumDomainLunchFromGroups(site, domain, groupMetrics);
    if (exact !== null) return exact;
  }
  if (horizon === 'border_15m' && site.domain_curves_border?.[domain]?.[15] != null) {
    return site.domain_curves_border[domain][15];
  }
  if (horizon === 'lunch_bell' && site.domain_curves_border?.[domain]?.[12] != null) {
    return site.domain_curves_border[domain][12];
  }
  const domEntry = readEntryHorizon(site.domain_10m?.[domain], horizon);
  if (domEntry !== null) return domEntry;
  if (horizon === 'point_10m' && site.domain_point_10m?.[domain] != null) {
    return site.domain_point_10m[domain];
  }
  if (horizon === 'border_15m' && site.domain_15m?.[domain] != null) {
    return site.domain_15m[domain];
  }
  if (domain === 'food') return readLegacyFoodColumns(site, horizon);
  // Without `domain_10m`, a domain is exactly the sum of its groups (primary-type counting).
  const domDef = getDomainById(domain);
  if (site.domain_10m?.[domain] == null && domDef && groupMetrics?.bySite[site.id]) {
    let sum = 0;
    for (const grp of domDef.groups) {
      sum += readGroupCount(site, grp.path, horizon, groupMetrics) ?? 0;
    }
    return sum;
  }
  return 0;
}

/** Group count from `group_10m`, `metrics_groups.json`, or the legacy strict-meals index columns. */
function readGroupCount(
  site: SiteSummary,
  groupPath: string,
  horizon: MetricHorizon,
  groupMetrics?: NormalizedGroupMetrics | null,
): number | null {
  const inline = readEntryHorizon(site.group_10m?.[groupPath], horizon);
  if (inline !== null) return inline;

  const rec = groupMetrics?.bySite[site.id]?.[groupPath];
  if (rec) {
    switch (horizon) {
      case 'border_10m':
        return rec.border_10m;
      case 'point_10m':
        return rec.point_10m ?? 0;
      case 'border_15m':
        return rec.border_15m ?? rec.border_10m;
      case 'lunch_bell':
        return rec.lunch_bell ?? rec.border_10m;
    }
  }

  if (groupPath === 'food.meals') {
    switch (horizon) {
      case 'border_10m':
        return site.border_10m_strict;
      case 'point_10m':
        return site.point_10m_strict;
      case 'border_15m':
        return site.curve_border_strict_0_25?.[15] ?? site.border_10m_strict;
      case 'lunch_bell':
        return (
          site.lunch_bell_strict ??
          site.curve_border_strict_0_25?.[12] ??
          site.border_10m_strict
        );
    }
  }
  return null;
}

function readTokenCount(
  site: SiteSummary,
  token: string,
  horizon: MetricHorizon,
  groupMetrics?: NormalizedGroupMetrics | null,
): number {
  if (token === ALL_LENS_TOKEN) {
    return TAXONOMY_DOMAINS.reduce(
      (sum, d) => sum + readDomainCount(site, d.domain, horizon, groupMetrics),
      0,
    );
  }
  const domDef = getDomainById(token);
  if (domDef) return readDomainCount(site, domDef.domain, horizon, groupMetrics);

  const typ = getTypeByPath(token);
  if (typ) return readTypeCount(site, typ.code, horizon, groupMetrics);

  return readGroupCount(site, token, horizon, groupMetrics) ?? 0;
}

/**
 * National walkability count for `site` under any lens: a domain (`food`), group (`food.boba`),
 * leaf type (`food.meals.ramen_noodles`), or a multi-part selection
 * (`food.meals.ramen_noodles,food.meals.pho`), at `border_10m`, `point_10m`, `border_15m`, or
 * `lunch_bell` (12.5 min). A selection's value is the sum of its parts: every POI is counted
 * once under its primary type and normalized parts never overlap, so the sum is exact.
 *
 * Selections containing leaf types read `groupMetrics.typeMetrics`; check `getLensDataStatus`
 * first, because until those load the type parts contribute 0.
 */
export function getLensCountForSite(
  site: SiteSummary,
  rawLens: string = 'food',
  horizon: MetricHorizon = 'border_10m',
  groupMetrics?: NormalizedGroupMetrics | null,
): number {
  const tokens = lensTokens(rawLens);

  // Legacy `?cat=sweet` links expand to coffee + boba + sweet; when no group metrics exist for
  // any of them, the v2.1 index columns give the same number as `broad - strict`.
  if (
    tokens.length === SWEET_GROUP_TOKENS.length &&
    tokens.every((t) => SWEET_GROUP_TOKENS.includes(t)) &&
    tokens.every((t) => readGroupCount(site, t, horizon, groupMetrics) === null)
  ) {
    return Math.max(
      0,
      readDomainCount(site, 'food', horizon, groupMetrics) -
        (readGroupCount(site, 'food.meals', horizon, groupMetrics) ?? 0),
    );
  }

  let sum = 0;
  for (const token of tokens) {
    sum += readTokenCount(site, token, horizon, groupMetrics);
  }
  return sum;
}

/**
 * Exact published count for a supported horizon, or null when a site has no
 * corresponding metric. The legacy count API above intentionally preserves
 * its historical fallback behavior for existing callers; analytical displays
 * should prefer this API so an absent shard cannot masquerade as zero.
 */
export function getExactLensCountForSite(
  site: SiteSummary,
  rawLens: string = 'food',
  horizon: MetricHorizon = 'border_10m',
  groupMetrics?: NormalizedGroupMetrics | null,
): number | null {
  const valid = (n: number | null | undefined): number | null =>
    typeof n === 'number' && Number.isFinite(n) && n >= 0 ? n : null;
  if (!hasPublishedDomains(site, rawLens)) return null;
  const minutes = horizon === 'border_15m' ? 15 : horizon === 'lunch_bell' ? 12.5 : 10;
  if (site.valid_until_min != null && site.valid_until_min < minutes) return null;
  const sumKnown = (values: (number | null)[]): number | null =>
    values.every((n) => n !== null)
      ? values.reduce<number>((sum, n) => sum + (n ?? 0), 0)
      : null;
  const exactEntry = (entry: MetricCountOrEntry | undefined): number | null => {
    if (horizon === 'lunch_bell' && entry != null && typeof entry === 'object' && !Array.isArray(entry)) {
      return valid(entry.lunch_bell);
    }
    return valid(readEntryHorizon(entry, horizon));
  };
  const id = site.id.toLowerCase();
  const groups = groupMetrics?.bySite[site.id] ?? groupMetrics?.bySite[id];
  const typeMetrics = groupMetrics?.typeMetrics;
  const typeRow = typeMetrics?.status === 'ready' ? typeMetrics.bySite[id] : undefined;
  const typeCount = (code: number): number | null =>
    typeRow === undefined ? null : valid(typeRow[code]?.[HORIZON_INDEX[horizon]] ?? 0);
  const legacyFood = (strict: boolean): number | null => {
    switch (horizon) {
      case 'border_10m': return valid(strict ? site.border_10m_strict : site.border_10m_broad);
      case 'point_10m': return valid(strict ? site.point_10m_strict : site.point_10m_broad);
      case 'border_15m': return valid(strict ? site.curve_border_strict_0_25?.[15] : site.border_15m_broad);
      case 'lunch_bell': return valid(strict ? site.lunch_bell_strict : site.lunch_bell_broad);
    }
  };
  const groupCount = (path: string): number | null => {
    const direct = exactEntry(site.group_10m?.[path]) ?? exactEntry(groups?.[path]);
    if (direct !== null) return direct;
    if (path === 'food.meals') {
      const legacy = legacyFood(true);
      if (legacy !== null) return legacy;
    }
    const group = TAXONOMY_DOMAINS.flatMap((domain) => domain.groups).find((g) => g.path === path);
    return group ? sumKnown(group.types.map((t) => typeCount(t.code))) : null;
  };
  const domainCount = (domain: TaxonomyDomainId): number | null => {
    if (getDomainCoverage(site, domain) === 'zero') return 0;
    const definition = getDomainById(domain);
    if (horizon === 'lunch_bell' && definition) {
      const groupSum = sumKnown(definition.groups.map((g) => groupCount(g.path)));
      if (groupSum !== null) return groupSum;
    }
    const curve = horizon === 'point_10m' ? site.domain_curves_point?.[domain] : site.domain_curves_border?.[domain];
    if (horizon !== 'lunch_bell') {
      const curveVal = valid(curve?.[minutes]);
      if (curveVal !== null) return curveVal;
    }
    const direct = exactEntry(site.domain_10m?.[domain]);
    if (direct !== null) return direct;
    if (horizon === 'point_10m') {
      const point = valid(site.domain_point_10m?.[domain]);
      if (point !== null) return point;
    }
    if (horizon === 'border_15m') {
      const border = valid(site.domain_15m?.[domain]);
      if (border !== null) return border;
    }
    if (domain === 'food') {
      const legacy = legacyFood(false);
      if (legacy !== null) return legacy;
    }
    return definition ? sumKnown(definition.groups.map((g) => groupCount(g.path))) : null;
  };
  const tokens = lensTokens(rawLens);
  if (tokens.length === SWEET_GROUP_TOKENS.length &&
      tokens.every((t) => SWEET_GROUP_TOKENS.includes(t))) {
    const broad = domainCount('food');
    const meals = groupCount('food.meals');
    if (broad !== null && meals !== null && broad >= meals) return broad - meals;
  }
  return sumKnown(tokens.map((token) => {
    if (token === ALL_LENS_TOKEN) return sumKnown(TAXONOMY_DOMAINS.map((d) => domainCount(d.domain)));
    if (getRequiredDomainsForLens(token).every(d => getDomainCoverage(site, d) === 'zero')) return 0;
    const domain = getDomainById(token);
    if (domain) return domainCount(domain.domain);
    const type = getTypeByPath(token);
    return type ? typeCount(type.code) : groupCount(token);
  }));
}

/** Common evaluator for all analytical consumers, preserving exact legacy cells. */
export function evaluateAccessibilityMetric(site: SiteSummary, query: MetricQuery, groups?: NormalizedGroupMetrics | null): MetricResult {
  return evaluateMetric(site, query, groups, getExactLensCountForSite);
}

/** Only request the optional arrival index for a covered measurement it can improve.
 * Whole-minute domain curves and published legacy cells already answer exact counts.
 * Time-to-place queries benefit from the finer half-minute resolution.
 */
export function needsArrivalMetrics(site: SiteSummary, query: MetricQuery, groups?: NormalizedGroupMetrics | null): boolean {
  const coverage = getRequiredDomainsForLens(query.lens).map(d => getDomainCoverage(site, d));
  if (coverage.some(c => c === 'unavailable' || c === 'legacy') || !coverage.includes('shard')) return false;
  if (query.measure === 'nearest' || query.measure === 'time_to_count') return true;
  if (query.minutes > (site.valid_until_min ?? 25)) return false;
  const legacy = groups?.arrivalMetrics ? { ...groups, arrivalMetrics: undefined } : groups;
  const endpoints: MetricQuery[] = [{ ...query, measure: 'count', origin: query.measure === 'ratio' ? 'boundary' : query.origin }];
  if (query.measure === 'ratio') endpoints.push({ ...query, measure: 'count', origin: 'point' });
  if (query.measure === 'gain') endpoints.push({ ...query, measure: 'count', minutes: query.fromMinutes ?? 0 });
  return endpoints.some(q => {
    // Wait for an already-requested type index at its supported horizons.
    const legacyCell = q.minutes === 10 || (q.origin === 'boundary' && (q.minutes === 15 || q.minutes === 12.5));
    if (legacyCell && lensNeedsTypeMetrics(q.lens) && getLensDataStatus(q.lens, legacy) === 'loading') return false;
    return evaluateAccessibilityMetric(site, q, legacy).status === 'unavailable';
  });
}

export function getPrimaryMeasurementResult(site: SiteSummary, lens: string, measurement: PrimaryMeasurement, groups?: NormalizedGroupMetrics | null): MetricResult {
  return evaluateAccessibilityMetric(site, measurementQuery(lens, measurement), groups);
}

export function computeBubbleRatio(
  site: SiteSummary,
  lens: string = 'food',
  groupMetrics?: NormalizedGroupMetrics | null,
): number | null {
  const b = getExactLensCountForSite(site, lens, 'border_10m', groupMetrics);
  const p = getExactLensCountForSite(site, lens, 'point_10m', groupMetrics);
  if (b === null || p === null) return null;
  if (p <= 0) {
    return b > 0 ? Infinity : null;
  }
  return b / p;
}

export function formatBubbleRatio(
  site: SiteSummary,
  lens: string = 'food',
  groupMetrics?: NormalizedGroupMetrics | null,
): string {
  const r = computeBubbleRatio(site, lens, groupMetrics);
  if (r === null) return '—';
  if (!Number.isFinite(r)) return '∞';
  return `${r.toFixed(1)}×`;
}

export function getEatsPer1k(
  site: SiteSummary,
  originMode: 'border' | 'point' = 'border',
  lens: string = 'food',
  groupMetrics?: NormalizedGroupMetrics | null,
): number | null {
  if (!site.ug_enrollment || site.ug_enrollment <= 0) {
    return null;
  }
  const norm = normalizeLens(lens);
  const count = getExactLensCountForSite(
    site,
    norm,
    originMode === 'border' ? 'border_10m' : 'point_10m',
    groupMetrics,
  );
  if (count === null) return null;
  if (norm === 'food') {
    if (originMode === 'border') {
      if (site.border_10m_per_1k != null) return site.border_10m_per_1k;
      return (site.border_10m_broad / site.ug_enrollment) * 1000;
    }
    if (site.point_10m_per_1k != null) return site.point_10m_per_1k;
    return (site.point_10m_broad / site.ug_enrollment) * 1000;
  }
  return Math.round(((count * 1000) / site.ug_enrollment) * 10) / 10;
}

export function matchesCohort(site: SiteSummary, cohort: CohortFilter): boolean {
  switch (cohort) {
    case 'all':
      return true;
    case 'uc':
      return site.group.includes('UC');
    case 'top50':
      return (
        site.group.includes('Top 50') ||
        (site.usnews_rank != null && site.usnews_rank <= 54)
      );
    case 'top200':
      return (
        site.group.includes('Top 50') ||
        site.group.includes('Top 200') ||
        (site.usnews_rank != null && site.usnews_rank <= 210)
      );
    case 'public':
      return site.control === 'Public';
    case 'private':
      return site.control === 'Private';
    case 'hs':
      return site.control === 'High School' || site.group === 'High School';
  }
}

export type ScatterXMetric =
  | 'usnews_rank'
  | 'boundary_10m'
  | 'ug_enrollment'
  | 'point_10m_broad'
  | 'point_10m_strict'
  | 'indie_pct_10m';

export type ScatterYMetric =
  | 'border_10m_broad'
  | 'boundary_10m'
  | 'border_10m_strict'
  | 'point_10m_broad'
  | 'point_10m_strict'
  | 'eats_per_1k'
  | 'indie_pct_10m'
  | 'border_barrier_lost';

export type UsMapMetric =
  | 'border_10m_broad'
  | 'boundary_10m'
  | 'border_10m_strict'
  | 'point_10m_broad'
  | 'point_10m_strict'
  | 'eats_per_1k'
  | 'indie_pct_10m'
  | 'bubble_ratio'
  | 'border_barrier_lost';

export type RankingsSortColumn =
  | 'border_10m_broad'
  | 'boundary_10m'
  | 'border_10m_strict'
  | 'point_10m_broad'
  | 'bubble_ratio'
  | 'eats_per_1k'
  | 'indie_pct_10m'
  | 'border_15m_broad'
  | 'usnews_rank'
  | 'name'
  | 'state'
  | `custom:${string}`;

export const SCATTER_X_OPTIONS: {
  id: ScatterXMetric;
  label: string;
  unit: string;
}[] = [
  { id: 'boundary_10m', label: '10 min boundary (Active Lens)', unit: '' },
  { id: 'usnews_rank', label: 'US News Rank (#)', unit: '#' },
  { id: 'ug_enrollment', label: 'Undergrad Enrollment', unit: '' },
  { id: 'point_10m_broad', label: '10m Center Walk (Active Lens)', unit: '' },
  { id: 'point_10m_strict', label: '10m Center Walk (Strict Meals)', unit: '' },
  { id: 'indie_pct_10m', label: 'Indie Local %', unit: '%' },
];

export const SCATTER_Y_OPTIONS: {
  id: ScatterYMetric;
  label: string;
  unit: string;
}[] = [
  { id: 'boundary_10m', label: '10 min boundary (Active Lens)', unit: '' },
  { id: 'border_10m_broad', label: '10m Border Walk (Active Lens)', unit: '' },
  { id: 'border_10m_strict', label: '10m Border Walk (Strict Meals)', unit: '' },
  { id: 'point_10m_broad', label: '10m Center Walk (Active Lens)', unit: '' },
  { id: 'point_10m_strict', label: '10m Center Walk (Strict Meals)', unit: '' },
  { id: 'eats_per_1k', label: 'Places per 1,000 Undergrads', unit: '/1k' },
  { id: 'indie_pct_10m', label: 'Indie Local %', unit: '%' },
  { id: 'border_barrier_lost', label: 'Barrier Traps Lost (810m)', unit: '' },
];

export const US_MAP_METRIC_OPTIONS: {
  id: UsMapMetric;
  label: string;
}[] = [
  { id: 'boundary_10m', label: '10 min boundary (Active Lens)' },
  { id: 'border_10m_broad', label: '10m Border Walk (Active Lens)' },
  { id: 'border_10m_strict', label: '10m Border Walk (Strict Meals)' },
  { id: 'point_10m_broad', label: '10m Center Walk (Active Lens)' },
  { id: 'point_10m_strict', label: '10m Center Walk (Strict Meals)' },
  { id: 'eats_per_1k', label: 'Places per 1,000 Undergrads' },
  { id: 'indie_pct_10m', label: 'Indie Local Share (%)' },
  { id: 'bubble_ratio', label: 'Campus Bubble Ratio (Border / Center)' },
  { id: 'border_barrier_lost', label: 'Crow-Flies Barrier Traps Lost' },
];

/** What a collection offers for rank / enrollment axes (from its `CollectionProfile`). */
export interface MetricContext {
  rank: { axis: string } | null;
  enrollment: { axis: string; per1kLabel: string } | null;
  per1k: boolean;
}

export function getUsMapMetricOptionsForContext(
  lensShortLabel: string,
  ctx: MetricContext,
  lunchBellActive = false,
  primaryHorizon: PrimaryMeasurement = lunchBellActive ? 'lunch_bell' : 'border_10m',
): { id: UsMapMetric; label: string }[] {
  const walkLabel = measurementLabel(primaryHorizon);
  const base: { id: UsMapMetric; label: string }[] = [
    { id: 'border_10m_broad', label: `Primary: ${walkLabel} (${lensShortLabel})` },
    { id: 'boundary_10m', label: `10 min boundary (${lensShortLabel})` },
    { id: 'point_10m_broad', label: `10 min main point (${lensShortLabel})` },
    { id: 'border_10m_strict', label: '10 min boundary (Meals Only)' },
    { id: 'point_10m_strict', label: '10 min main point (Meals Only)' },
  ];
  if (ctx.per1k && ctx.enrollment) {
    base.push({
      id: 'eats_per_1k',
      label: `10 min boundary: ${lensShortLabel} ${ctx.enrollment.per1kLabel}`,
    });
  }
  base.push(
    { id: 'indie_pct_10m', label: 'Indie Local Share (Food, %)' },
    { id: 'bubble_ratio', label: 'Bubble Ratio (Boundary / Main Point)' },
    { id: 'border_barrier_lost', label: 'Barrier Traps Lost (Food, 810m)' },
  );
  return base;
}

export function getScatterOptionsForContext(
  lensShortLabel: string,
  ctx: MetricContext,
  lunchBellActive = false,
  primaryHorizon: PrimaryMeasurement = lunchBellActive ? 'lunch_bell' : 'border_10m',
): {
  xOptions: { id: ScatterXMetric; label: string; unit: string }[];
  yOptions: { id: ScatterYMetric; label: string; unit: string }[];
} {
  const walkLabel = measurementLabel(primaryHorizon);

  const xOptions: { id: ScatterXMetric; label: string; unit: string }[] = [];
  if (ctx.rank) {
    xOptions.push({ id: 'usnews_rank', label: ctx.rank.axis, unit: '#' });
  }
  if (ctx.enrollment) {
    xOptions.push({ id: 'ug_enrollment', label: ctx.enrollment.axis, unit: '' });
  }
  xOptions.push(
    { id: 'boundary_10m', label: `10 min boundary (${lensShortLabel})`, unit: '' },
    {
      id: 'point_10m_broad',
      label: `10 min main point (${lensShortLabel})`,
      unit: '',
    },
    {
      id: 'point_10m_strict',
      label: '10 min main point (Meals Only)',
      unit: '',
    },
    { id: 'indie_pct_10m', label: 'Indie Local % (Food)', unit: '%' },
  );

  const yOptions: { id: ScatterYMetric; label: string; unit: string }[] = [
    {
      id: 'border_10m_broad',
      label: `Primary: ${walkLabel} (${lensShortLabel})`,
      unit: metricUnit(measurementQuery('food', primaryHorizon)) === 'minutes' ? 'min' : '',
    },
    { id: 'boundary_10m', label: `10 min boundary (${lensShortLabel})`, unit: '' },
    {
      id: 'point_10m_broad',
      label: `10 min main point (${lensShortLabel})`,
      unit: '',
    },
    {
      id: 'border_10m_strict',
      label: '10 min boundary (Meals Only)',
      unit: '',
    },
    {
      id: 'point_10m_strict',
      label: '10 min main point (Meals Only)',
      unit: '',
    },
  ];
  if (ctx.per1k && ctx.enrollment) {
    yOptions.push({
      id: 'eats_per_1k',
      label: `10 min boundary: ${lensShortLabel} ${ctx.enrollment.per1kLabel}`,
      unit: '/1k',
    });
  }
  yOptions.push(
    { id: 'indie_pct_10m', label: 'Indie Local % (Food)', unit: '%' },
    { id: 'border_barrier_lost', label: 'Barrier Traps Lost (Food, 810m)', unit: '' },
  );

  return { xOptions, yOptions };
}

export function getMetricValue(
  site: SiteSummary,
  metric: ScatterXMetric | ScatterYMetric | UsMapMetric,
  lens: string = 'food',
  groupMetrics?: NormalizedGroupMetrics | null,
  lunchBellActive = false,
  primaryHorizon: PrimaryMeasurement = lunchBellActive ? 'lunch_bell' : 'border_10m',
): number | null {
  switch (metric) {
    case 'usnews_rank':
      return site.usnews_rank ?? null;
    case 'ug_enrollment':
      return site.ug_enrollment ?? null;
    case 'border_10m_broad':
      return getPrimaryMeasurementResult(site, lens, primaryHorizon, groupMetrics).value;
    case 'border_10m_strict':
      return getExactLensCountForSite(site, 'food.meals', 'border_10m', groupMetrics);
    case 'boundary_10m':
      return getExactLensCountForSite(site, lens, 'border_10m', groupMetrics);
    case 'point_10m_broad':
      return getExactLensCountForSite(site, lens, 'point_10m', groupMetrics);
    case 'point_10m_strict':
      return getExactLensCountForSite(site, 'food.meals', 'point_10m', groupMetrics);
    case 'eats_per_1k':
      return getEatsPer1k(site, 'border', lens, groupMetrics);
    case 'indie_pct_10m':
      return site.indie_pct_10m;
    case 'border_barrier_lost':
      return site.border_barrier_lost;
    case 'bubble_ratio': {
      const r = computeBubbleRatio(site, lens, groupMetrics);
      return r !== null && Number.isFinite(r) ? r : null;
    }
  }
}

export function formatMetricValue(
  val: number | null,
  metric: ScatterXMetric | ScatterYMetric | UsMapMetric,
  primaryHorizon?: PrimaryMeasurement,
): string {
  if (metric === 'border_10m_broad' && primaryHorizon) return formatQueryValue(val, measurementQuery('food', primaryHorizon));
  if (val === null || Number.isNaN(val)) return '—';
  switch (metric) {
    case 'usnews_rank':
      return `#${Math.round(val)}`;
    case 'ug_enrollment':
    case 'boundary_10m':
    case 'border_10m_broad':
    case 'border_10m_strict':
    case 'point_10m_broad':
    case 'point_10m_strict':
    case 'border_barrier_lost':
      return Math.round(val).toLocaleString();
    case 'eats_per_1k':
      return `${val.toFixed(1)} / 1k`;
    case 'indie_pct_10m':
      return `${val.toFixed(1)}%`;
    case 'bubble_ratio':
      return `${val.toFixed(1)}×`;
  }
}

/**
 * Projects a non-negative count/rate onto a linear or log10(v + 1) scale.
 * Preserves 0 -> 0 while spreading compressed 10..200 values cleanly against 2,500+ urban outliers.
 */
export function projectScaleValue(val: number, mode: ScaleMode): number {
  if (mode === 'log') {
    return Math.log10(Math.max(0, val) + 1);
  }
  return val;
}

const LOG_CANDIDATE_STEPS = [
  0, 2, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000,
];

/**
 * Computes clean human-readable axis ticks from 0 up to the step covering maxVal for log10(v + 1) axes.
 */
export function computeLogTicks(maxVal: number): number[] {
  const safeMax = Math.max(5, maxVal);
  let topIdx = LOG_CANDIDATE_STEPS.findIndex((s) => s >= safeMax);
  if (topIdx === -1) topIdx = LOG_CANDIDATE_STEPS.length - 1;
  const subset = LOG_CANDIDATE_STEPS.slice(0, topIdx + 1);
  if (subset.length <= 7) return subset;
  const preferred = [0, 5, 15, 50, 150, 500, 1500, 5000, 10000];
  const top = subset[subset.length - 1];
  const out = preferred.filter((t) => t < top);
  out.push(top);
  return out;
}
