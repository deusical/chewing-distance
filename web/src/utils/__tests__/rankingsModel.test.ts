import { describe, expect, it, vi } from 'vitest';
import type { SiteSummary } from '../../types/data';
import { buildRankingRows, getRankingReferenceColumns, sortRankingRows, summarizeRankingRows } from '../rankingsModel';
import { evaluateAccessibilityMetric } from '../metrics';
import type { MetricQuery, MetricResult } from '../metricEngine';

const count: MetricQuery = { lens: 'grocery', origin: 'boundary', minutes: 10, measure: 'count' };
const nearest: MetricQuery = { ...count, measure: 'nearest' };
const site = (id: string, value: number | null, point = 0): SiteSummary => ({
  id, name: id, short_name: id, state: 'CA', graph_hash: 'g', valid_until_min: 25,
  poi_hashes: { food: 'f', ...(value === null || value === 0 ? {} : { grocery: 'p' }) },
  domain_10m: value === null ? {} : { grocery: [value, point] },
}) as unknown as SiteSummary;
const sites = [site('missing', null), site('zero', 0), site('positive', 3), site('ratio', 5, 2)];
const context = {
  lens: 'grocery', lensLabel: 'Grocery', horizon: 'border_10m' as const, primaryQuery: count,
  sort: 'point_10m_broad' as const, expanded: false, customCount: 0, per1k: false, per1kLabel: '',
};

describe('rankings row model', () => {
  it('shares reference values between sort and display, including zero, missing and infinite bubble ratio', () => {
    const columns = getRankingReferenceColumns(context);
    expect(columns.map(c => c.id)).toEqual(['point_10m_broad', 'bubble_ratio']);
    const counted = columns.map(c => ({ ...c, read: vi.fn(c.read) }));
    const results = new Map(sites.map(s => [s.id, evaluateAccessibilityMetric(s, count)]));
    const rows = buildRankingRows(sites, results, new Map(), counted);
    const sorted = sortRankingRows(rows, 'point_10m_broad', false, count, []);
    expect(sorted.map(r => r.site.id)).toEqual(['ratio', 'positive', 'zero', 'missing']);
    const display = columns[0].format;
    expect(sorted.map(r => display(r.references.get('point_10m_broad') ?? null))).toEqual(['2', '0', '0', '—']);
    const ratioSorted = sortRankingRows(rows, 'bubble_ratio', false, count, []);
    expect(ratioSorted.map(r => r.site.id)).toEqual(['positive', 'ratio', 'missing', 'zero']);
    expect(columns[1].format(ratioSorted[0].references.get('bubble_ratio') ?? null)).toBe('∞');
    expect(counted.every(c => c.read.mock.calls.length === sites.length)).toBe(true);
  });

  it('sorts custom results independently and distinguishes censored and missing data in summaries', () => {
    const result = (value: number | null, status: MetricResult['status']): MetricResult => ({ value, status, unit: 'minutes', horizonMinutes: 10 });
    const primary = new Map<string, MetricResult>([
      ['missing', result(null, 'unavailable')], ['zero', result(null, 'not_reached')],
      ['positive', result(1, 'known')], ['ratio', result(3, 'known')],
    ]);
    const custom = new Map(sites.map(s => [s.id, [evaluateAccessibilityMetric(s, count)]]));
    const rows = buildRankingRows(sites, primary, custom, []);
    const customColumns = [{ id: 'c1', query: count }];
    expect(sortRankingRows(rows, 'custom:c1', false, nearest, customColumns).map(r => r.site.id)).toEqual(['ratio', 'positive', 'zero', 'missing']);
    expect(sortRankingRows(rows, 'border_10m_broad', true, nearest, customColumns).map(r => r.site.id)).toEqual(['positive', 'ratio', 'missing', 'zero']);
    expect(summarizeRankingRows(rows, nearest)).toMatchObject({ count: 4, knownPrimary: 2, notReached: 1, topPrimaryVal: 1, medianPrimary: 2, zeroPrimary: 0 });
    expect(summarizeRankingRows(buildRankingRows(sites, new Map(sites.map(s => [s.id, evaluateAccessibilityMetric(s, count)])), custom, []), count))
      .toMatchObject({ count: 4, knownPrimary: 3, zeroPrimary: 1, notReached: 0, medianPrimary: 3, topPrimaryVal: 5 });
  });

  it('keeps a deliberately sorted reference visible in compact mode, avoiding duplicate defaults', () => {
    const point = getRankingReferenceColumns({ ...context, horizon: 'point_10m', sort: 'border_10m_broad' });
    expect(point.map(c => c.id)).toEqual(['boundary_10m', 'bubble_ratio']);
    const custom = getRankingReferenceColumns({ ...context, sort: 'border_15m_broad', customCount: 2 });
    expect(custom.map(c => c.id)).toEqual(['border_15m_broad']);
  });
});
