import type { NormalizedGroupMetrics, SiteSummary } from '../types/data';
import { getDomainById, getRequiredDomainsForLens, getTypeByCode, getTypeByPath, lensTokens, parseLensCodes } from './taxonomy';
import { getDomainCoverage } from './domainCoverage';

export type MetricOrigin = 'boundary' | 'point';
export type MetricMeasure = 'count' | 'time_to_count' | 'nearest' | 'gain' | 'ratio';
export interface MetricQuery {
  lens: string;
  origin: MetricOrigin;
  measure: MetricMeasure;
  minutes: number;
  count?: number;
  fromMinutes?: number;
}
export interface MetricResult {
  value: number | null;
  status: 'known' | 'unavailable' | 'not_reached';
  unit: 'places' | 'minutes' | 'ratio';
  resolutionMinutes?: number;
  horizonMinutes?: number;
}

export type ArrivalBin = [number, number];
export interface ArrivalSite {
  graph_hash?: string;
  poi_hashes?: Record<string, string>;
  types: Record<string, [ArrivalBin[], ArrivalBin[]]>;
}
export interface ArrivalMetricsState {
  status: 'idle' | 'loading' | 'ready' | 'unavailable';
  reason?: 'not_published' | 'failed';
  bySite: Record<string, ArrivalSite>;
}

/** URL-safe measurement ID; the active lens is independent shared state. */
export type DynamicMeasurement = `${MetricMeasure}:${MetricOrigin}:${number}` |
  `${MetricMeasure}:${MetricOrigin}:${number}:${number}`;
export type LegacyMeasurement = 'border_10m' | 'point_10m' | 'border_15m' | 'lunch_bell';
export type PrimaryMeasurement = LegacyMeasurement | DynamicMeasurement;

export function parseMeasurement(raw: string | null | undefined): PrimaryMeasurement | null {
  if (raw === 'border_10m' || raw === 'point_10m' || raw === 'border_15m' || raw === 'lunch_bell') return raw;
  if (!raw || !/^(count|nearest|time_to_count|gain|ratio):(boundary|point):\d{1,2}(?::\d{1,4})?$/.test(raw)) return null;
  const [measure, , m, extra] = raw.split(':');
  const mins = Number(m);
  if (mins < 1 || mins > 25) return null;
  if (measure === 'time_to_count' ? extra === undefined || Number(extra) < 1 || Number(extra) > 9999 :
      measure === 'gain' ? extra === undefined || Number(extra) >= mins : extra !== undefined) return null;
  return raw as DynamicMeasurement;
}

export function measurementQuery(lens: string, measurement: PrimaryMeasurement): MetricQuery {
  if (measurement === 'border_10m' || measurement === 'point_10m' || measurement === 'border_15m' || measurement === 'lunch_bell') {
    return { lens, measure: 'count', origin: measurement === 'point_10m' ? 'point' : 'boundary',
      minutes: measurement === 'border_15m' ? 15 : measurement === 'lunch_bell' ? 12.5 : 10 };
  }
  const [measure, origin, minutes, extra] = measurement.split(':');
  return { lens, measure: measure as MetricMeasure, origin: origin as MetricOrigin, minutes: Number(minutes),
    ...(measure === 'time_to_count' ? { count: Number(extra) } : measure === 'gain' ? { fromMinutes: Number(extra) } : {}) };
}

export function measurementId(query: MetricQuery): PrimaryMeasurement {
  const { measure, origin, minutes, count, fromMinutes } = query;
  if (measure === 'count') {
    if (minutes === 10) return origin === 'point' ? 'point_10m' : 'border_10m';
    if (origin === 'boundary' && minutes === 15) return 'border_15m';
    if (origin === 'boundary' && minutes === 12.5) return 'lunch_bell';
  }
  return `${measure}:${origin}:${minutes}${measure === 'time_to_count' ? ':' + (count ?? 10) : measure === 'gain' ? ':' + (fromMinutes ?? 0) : ''}` as DynamicMeasurement;
}

export function queryLabel(q: MetricQuery): string {
  const origin = q.origin === 'point' ? 'main point' : 'boundary';
  switch (q.measure) {
    case 'count': return `${q.minutes} min ${origin}`;
    case 'nearest': return `Nearest place · ${origin} (≤${q.minutes} min)`;
    case 'time_to_count': return `Time to ${q.count ?? 10} places · ${origin} (≤${q.minutes} min)`;
    case 'gain': return `Gain ${q.fromMinutes ?? 0}–${q.minutes} min · ${origin}`;
    case 'ratio': return `${q.minutes} min boundary / point`;
  }
}
export const lowerIsBetter = (q: MetricQuery): boolean => q.measure === 'nearest' || q.measure === 'time_to_count';
export const metricUnit = (q: MetricQuery): MetricResult['unit'] => lowerIsBetter(q) ? 'minutes' : q.measure === 'ratio' ? 'ratio' : 'places';
export function formatQueryValue(value: number | null, q: MetricQuery): string {
  if (value === null || !Number.isFinite(value)) return '—';
  if (metricUnit(q) === 'ratio') return `${value.toFixed(1)}×`;
  return value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + (lowerIsBetter(q) ? ' min' : '');
}
export function formatQueryResult(r: MetricResult): string {
  if (r.status === 'not_reached') return `>${r.horizonMinutes ?? 25} min`;
  if (r.value === null) return '—';
  if (r.unit === 'ratio') return `${r.value.toFixed(1)}×`;
  return r.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + (r.unit === 'minutes' ? ' min' : '');
}

type LegacyCountReader = (site: SiteSummary, lens: string, horizon: LegacyMeasurement, groups?: NormalizedGroupMetrics | null) => number | null;
const valid = (n: unknown): number | null => typeof n === 'number' && Number.isFinite(n) && n >= 0 ? n : null;

function arrivalRow(site: SiteSummary, groups?: NormalizedGroupMetrics | null): ArrivalSite | undefined {
  const row = groups?.arrivalMetrics?.status === 'ready' ? groups.arrivalMetrics.bySite[site.id] : undefined;
  if (!row) return;
  // Never combine a new metric shard with stale geometry/POI data.
  if (!site.graph_hash || site.graph_hash !== row.graph_hash) return;
  const current = site.poi_hashes ?? {};
  const indexed = row.poi_hashes ?? {};
  if (Object.keys(current).length !== Object.keys(indexed).length ||
    Object.entries(current).some(([k, v]) => indexed[k] !== v)) return;
  return row;
}

/** Exact counts at supported bin boundaries; no interpolation or legacy zero fallback. */
function indexedCount(site: SiteSummary, lens: string, origin: MetricOrigin, minutes: number,
  groups: NormalizedGroupMetrics | null | undefined, legacy: LegacyCountReader): number | null {
  if (!Number.isFinite(minutes) || minutes < 0 || minutes > 25 ||
      minutes > (site.valid_until_min ?? 25)) return null;
  const horizon: LegacyMeasurement | null = origin === 'point' && minutes === 10 ? 'point_10m' :
    origin === 'boundary' && minutes === 10 ? 'border_10m' :
    origin === 'boundary' && minutes === 15 ? 'border_15m' :
    origin === 'boundary' && minutes === 12.5 ? 'lunch_bell' : null;
  if (horizon) {
    const v = legacy(site, lens, horizon, groups);
    if (v !== null) return v;
  }
  if (!Number.isInteger(minutes)) return null;
  const tokens = lensTokens(lens);
  const domains = origin === 'boundary' ? site.domain_curves_border : site.domain_curves_point;
  const read = (token: string): number | null => {
    if (token === 'all') {
      const keys = ['food','grocery','health','transit','third_places','fitness','essentials'];
      const values = keys.map(read);
      return values.every(v => v !== null) ? values.reduce<number>((s, v) => s + (v ?? 0), 0) : null;
    }
    if (getRequiredDomainsForLens(token).every(d => getDomainCoverage(site, d) === 'zero')) return 0;
    if (getDomainById(token)) {
      const v = valid(domains?.[token]?.[minutes]);
      if (v !== null) return v;
      if (token === 'food') return valid((origin === 'boundary' ? site.curve_border_broad_0_25 : site.curve_point_broad_0_25)?.[minutes]);
      return null;
    }
    if (token === 'food.meals') return valid((origin === 'boundary' ? site.curve_border_strict_0_25 : site.curve_point_strict_0_25)?.[minutes]);
    if (getTypeByPath(token)) return null;
    const entry = groups?.bySite[site.id]?.[token] ?? groups?.bySite[site.id.toLowerCase()]?.[token];
    return valid((origin === 'boundary' ? entry?.curve_border_0_25 : entry?.curve_point_0_25)?.[minutes]);
  };
  const values = tokens.map(read);
  return values.length && values.every(v => v !== null) ? values.reduce<number>((s, v) => s + (v ?? 0), 0) : null;
}

export function evaluateMetric(site: SiteSummary, query: MetricQuery, groups: NormalizedGroupMetrics | null | undefined, legacy: LegacyCountReader): MetricResult {
  const unit = metricUnit(query);
  const unavailable: MetricResult = { value: null, status: 'unavailable', unit };
  const known = (value: number): MetricResult => ({ value, status: 'known', unit });
  const { lens, origin, minutes } = query;
  let codes: ReadonlySet<number>;
  try { codes = parseLensCodes(lens); } catch { return unavailable; }
  if (!codes.size) return unavailable;
  const domains = [...new Set([...codes].map(code => getTypeByCode(code)?.domain))];
  if (domains.some(domain => !domain || getDomainCoverage(site, domain) === 'unavailable')) return unavailable;
  const allZero = domains.every(domain => domain && getDomainCoverage(site, domain) === 'zero');
  const row = arrivalRow(site, groups);
  const indexed = row && domains.every(domain => domain &&
    (getDomainCoverage(site, domain) === 'zero' || !!row.poi_hashes?.[domain])) ? row : undefined;
  const curves: Partial<Record<MetricOrigin, number[]>> = {};
  const at = (m: number, o = origin): number | null => {
    if (!Number.isFinite(m) || m < 0 || m > 25 || m > (site.valid_until_min ?? 25)) return null;
    if (allZero) return 0;
    if (indexed && Number.isInteger(m * 2)) {
      let curve = curves[o];
      if (!curve) {
        curve = Array<number>(51).fill(0);
        for (const code of codes) {
          const domain = getTypeByCode(code)?.domain;
          if (domain && getDomainCoverage(site, domain) === 'zero') continue;
          for (const [bin, count] of indexed.types[String(code)]?.[o === 'boundary' ? 0 : 1] ?? []) curve[bin] += count;
        }
        for (let bin = 1; bin < curve.length; bin++) curve[bin] += curve[bin - 1];
        curves[o] = curve;
      }
      return curve[m * 2];
    }
    return indexedCount(site, lens, o, m, groups, legacy);
  };
  if (query.measure === 'count') {
    const n = at(minutes);
    return n === null ? unavailable : known(n);
  }
  if (query.measure === 'gain' || query.measure === 'ratio') {
    const a = at(minutes, query.measure === 'ratio' ? 'boundary' : origin);
    const b = query.measure === 'ratio' ? at(minutes, 'point') : at(query.fromMinutes ?? 0);
    if (a === null || b === null || (query.measure === 'ratio' && b === 0) ||
      (query.measure === 'gain' && ((query.fromMinutes ?? 0) > minutes || a < b))) return unavailable;
    return known(query.measure === 'ratio' ? a / b : a - b);
  }
  const target = query.measure === 'nearest' ? 1 : query.count ?? 10;
  if (!Number.isInteger(target) || target < 1) return unavailable;
  if (!Number.isFinite(minutes) || minutes < 0 || minutes > 25) return unavailable;
  if (allZero) return { ...unavailable, status: 'not_reached', horizonMinutes: Math.min(minutes, site.valid_until_min ?? 25) };
  const resolutionMinutes = indexed ? 0.5 : 1;
  const end = Math.floor(Math.min(minutes, site.valid_until_min ?? 25, 25) / resolutionMinutes) * resolutionMinutes;
  for (let m = 0; m <= end; m += resolutionMinutes) {
    const n = at(m);
    if (n === null) return unavailable; // cannot infer earliest time across missing bins
    if (n >= target) return { ...known(m), resolutionMinutes, horizonMinutes: end };
  }
  return { ...unavailable, status: 'not_reached', resolutionMinutes, horizonMinutes: end };
}
