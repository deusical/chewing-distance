import type { NormalizedGroupMetrics, SiteSummary } from '../types/data';
import type { CustomMetricColumn } from './analyticalWorkspace';
import { lowerIsBetter, type MetricQuery, type MetricResult, type PrimaryMeasurement } from './metricEngine';
import { computeBubbleRatio, getEatsPer1k, getExactLensCountForSite, type RankingsSortColumn } from './metrics';

type SortValue = number | string | null;
type ReferenceId = Exclude<RankingsSortColumn, 'name' | 'border_10m_broad' | `custom:${string}`>;
export interface RankingReferenceColumn {
  id: ReferenceId;
  label: string;
  className: string;
  title?: string;
  beforePrimary?: boolean;
  read: (site: SiteSummary) => SortValue;
  format: (value: SortValue) => string;
}

interface ColumnContext {
  lens: string;
  lensLabel: string;
  horizon: PrimaryMeasurement;
  primaryQuery: MetricQuery;
  groups?: NormalizedGroupMetrics | null;
  sort: RankingsSortColumn;
  expanded: boolean;
  customCount: number;
  rankLabel?: string;
  per1k: boolean;
  per1kLabel: string;
}

const countText = (v: SortValue) => v === null ? '—' : v.toLocaleString();
const ratioText = (v: SortValue) => v === null ? '—' : v === Infinity ? '∞' : `${Number(v).toFixed(1)}×`;

/** One definition controls reference column eligibility, label, sort and display. */
export function getRankingReferenceColumns(c: ColumnContext): RankingReferenceColumn[] {
  const visible = (id: ReferenceId) => c.expanded || c.sort === id;
  const count = (lens: string, horizon: 'border_10m' | 'point_10m' | 'border_15m') =>
    (s: SiteSummary) => getExactLensCountForSite(s, lens, horizon, c.groups);
  const column = (id: ReferenceId, label: string, read: RankingReferenceColumn['read'],
    opts: Partial<Omit<RankingReferenceColumn, 'id' | 'label' | 'read'>> = {}): RankingReferenceColumn =>
    ({ id, label, read, className: 'num', format: countText, ...opts });
  const result: RankingReferenceColumn[] = [];
  if (visible('state')) result.push(column('state', 'State', s => s.state, { className: 'col-state', beforePrimary: true }));
  if (c.rankLabel && visible('usnews_rank')) result.push(column('usnews_rank', c.rankLabel, s => s.usnews_rank ?? null,
    { className: 'num col-rank-ext', beforePrimary: true, format: v => v === null ? '—' : '#' + v }));
  if (c.sort === 'boundary_10m' || c.horizon === 'point_10m' || (c.horizon !== 'border_10m' && c.expanded))
    result.push(column('boundary_10m', '10 min boundary', count(c.lens, 'border_10m'), { className: 'num col-reference-metric', title: c.lensLabel }));
  if (visible('border_10m_strict')) result.push(column('border_10m_strict', '10 min boundary (Meals)', count('food.meals', 'border_10m'),
    { title: 'All meals and restaurants within 10 min of the boundary, regardless of active lens' }));
  if (c.sort === 'point_10m_broad' || (c.horizon !== 'point_10m' && (c.expanded || !c.customCount)))
    result.push(column('point_10m_broad', '10 min main point', count(c.lens, 'point_10m'), { className: 'num col-reference-metric', title: c.lensLabel }));
  if (visible('bubble_ratio') || (!c.customCount && c.primaryQuery.measure !== 'ratio'))
    result.push(column('bubble_ratio', 'Bubble ratio', s => computeBubbleRatio(s, c.lens, c.groups),
      { className: 'num col-bubble-ratio', title: '10-minute boundary count divided by 10-minute main point count', format: ratioText }));
  if (c.per1k && visible('eats_per_1k')) result.push(column('eats_per_1k', c.per1kLabel, s => getEatsPer1k(s, 'border', c.lens, c.groups),
    { title: c.lensLabel, format: v => v === null ? '—' : Number(v).toFixed(1) }));
  if (visible('indie_pct_10m')) result.push(column('indie_pct_10m', 'Not marked as chains (Food)', s => s.indie_pct_10m,
    { title: 'Share of Food & Drink places not marked as chains within a 10-minute walk; independent of the active lens', format: v => v === null ? '—' : Number(v).toFixed(1) + '%' }));
  if (c.sort === 'border_15m_broad' || (c.horizon !== 'border_15m' && visible('border_15m_broad')))
    result.push(column('border_15m_broad', '15 min boundary', count(c.lens, 'border_15m'), { title: c.lensLabel }));
  return result;
}

export interface RankingRow {
  site: SiteSummary;
  primary: MetricResult;
  custom: readonly MetricResult[];
  references: ReadonlyMap<ReferenceId, SortValue>;
}

export function buildRankingRows(
  sites: readonly SiteSummary[], primary: ReadonlyMap<string, MetricResult>,
  custom: ReadonlyMap<string, readonly MetricResult[]>, columns: readonly RankingReferenceColumn[],
): RankingRow[] {
  return sites.map(site => ({
    site, primary: primary.get(site.id)!, custom: custom.get(site.id) ?? [],
    references: new Map(columns.map(column => [column.id, column.read(site)])),
  }));
}

export function sortRankingRows(rows: readonly RankingRow[], sort: RankingsSortColumn, ascending: boolean,
  primaryQuery: MetricQuery, customColumns: readonly CustomMetricColumn[]): RankingRow[] {
  const direction = ascending ? 1 : -1;
  const customIndex = sort.startsWith('custom:') ? customColumns.findIndex(c => `custom:${c.id}` === sort) : -1;
  const value = (r: RankingRow): SortValue => sort === 'name' ? r.site.short_name
    : sort === 'border_10m_broad' ? r.primary.value
    : sort.startsWith('custom:') ? r.custom[customIndex]?.value ?? null
    : r.references.get(sort as ReferenceId) ?? null;
  return [...rows].sort((a, b) => {
    const av = value(a), bv = value(b);
    const nameTie = () => a.site.short_name.localeCompare(b.site.short_name);
    if (sort === 'state' && av === bv) {
      const ap = a.primary.value, bp = b.primary.value;
      return ap === null ? (bp === null ? 0 : 1) : bp === null ? -1 : lowerIsBetter(primaryQuery) ? ap - bp : bp - ap;
    }
    if (av === bv) return sort === 'usnews_rank' || sort === 'name' ? 0 : nameTie();
    if (av === null) return 1;
    if (bv === null) return -1;
    return direction * (typeof av === 'string' ? av.localeCompare(String(bv)) : av - Number(bv));
  });
}

/** Numeric summaries exclude unavailable and censored results; evaluated
 * coverage includes both numeric results and confirmed targets not reached. */
export function summarizeRankingRows(rows: readonly RankingRow[], query: MetricQuery) {
  if (!rows.length) return null;
  const numeric = rows.flatMap(row => row.primary.status === 'known' && row.primary.value !== null &&
    Number.isFinite(row.primary.value) ? [{ site: row.site, value: row.primary.value }] : []);
  const direction = lowerIsBetter(query) ? 1 : -1;
  numeric.sort((a, b) => direction * (a.value - b.value) || a.site.short_name.localeCompare(b.site.short_name));
  const n = numeric.length;
  return {
    count: rows.length,
    knownPrimary: n,
    topPrimary: numeric[0]?.site ?? null,
    topPrimaryVal: numeric[0]?.value ?? null,
    medianPrimary: n ? (numeric[Math.floor((n - 1) / 2)].value + numeric[Math.floor(n / 2)].value) / 2 : null,
    zeroPrimary: numeric.filter(row => row.value === 0).length,
    notReached: rows.filter(row => row.primary.status === 'not_reached').length,
    maxPrimaryCount: Math.max(1, ...numeric.map(row => row.value)),
  };
}
