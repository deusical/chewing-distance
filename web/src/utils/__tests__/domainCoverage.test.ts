import { describe, expect, it } from 'vitest';
import type { NormalizedGroupMetrics, SiteSummary } from '../../types/data';
import { getDomainCoverage, hasPublishedDomains } from '../domainCoverage';
import { evaluateAccessibilityMetric, getExactLensCountForSite, needsArrivalMetrics } from '../metrics';
import type { MetricQuery } from '../metricEngine';
import { parseLensCodes } from '../taxonomy';

const site = {
  id: 'omitted_zero', graph_hash: 'g', poi_hashes: { food: 'f' }, valid_until_min: 25,
  domain_10m: { food: [4, 2], grocery: [0, 0], transit: [0, 0], health: [0, 0],
    third_places: [0, 0], fitness: [0, 0], essentials: [0, 0] },
  domain_curves_border: { food: Array.from({ length: 26 }, (_, m) => m === 0 ? 0 : 4) },
  domain_curves_point: { food: Array.from({ length: 26 }, (_, m) => m === 0 ? 0 : 2) },
} as unknown as SiteSummary;
const foodCode = [...parseLensCodes('food')][0];
const groceryCode = [...parseLensCodes('grocery')][0];
const query: MetricQuery = { lens: 'grocery', origin: 'boundary', measure: 'count', minutes: 10 };
const evaluate = (patch: Partial<MetricQuery>, summary = site, groups?: NormalizedGroupMetrics) =>
  evaluateAccessibilityMetric(summary, { ...query, ...patch }, groups);

describe('omitted empty domain coverage (split release contract)', () => {
  it('distinguishes advertised shards, explicit omitted zeros and legacy', () => {
    expect(getDomainCoverage(site, 'food')).toBe('shard');
    expect(getDomainCoverage(site, 'grocery')).toBe('zero');
    expect(getDomainCoverage({ ...site, poi_hashes: { ...site.poi_hashes, grocery: 'r' } }, 'grocery')).toBe('shard');
    expect(getDomainCoverage({ ...site, poi_hashes: undefined }, 'grocery')).toBe('legacy');
    expect(getDomainCoverage({ ...site, graph_hash: undefined }, 'grocery')).toBe('legacy');
    expect(getDomainCoverage({ ...site, poi_hashes: {} }, 'grocery')).toBe('zero');
    expect(hasPublishedDomains(site, 'all')).toBe(true);
  });

  it.each([undefined, null, 0, [0], [0, 1], [0, 0, 0], ['0', 0], { border_10m: 0, point_10m: 0 }])(
    'rejects noncanonical omitted-domain count %j', cell => {
      const summary = { ...site, domain_10m: { ...site.domain_10m, grocery: cell } } as SiteSummary;
      expect(getDomainCoverage(summary, 'grocery')).toBe('unavailable');
      expect(hasPublishedDomains(summary, 'food,grocery')).toBe(false);
      expect(evaluate({ lens: 'food,grocery' }, summary).status).toBe('unavailable');
      expect(getExactLensCountForSite(summary, 'grocery')).toBeNull();
      expect(needsArrivalMetrics(summary, { ...query, measure: 'nearest' })).toBe(false);
    },
  );

  it('never treats an invalid advertised hash as omitted zero', () => {
    const summary = { ...site, poi_hashes: { ...site.poi_hashes, grocery: '' } };
    expect(getDomainCoverage(summary, 'grocery')).toBe('unavailable');
  });

  it('returns exact domain/group/leaf zeros without sparse national type metrics', () => {
    const group = 'transit.rail';
    const leaf = 'grocery.supermarket.supermarket';
    for (const horizon of ['border_10m', 'point_10m', 'border_15m', 'lunch_bell'] as const) {
      expect(getExactLensCountForSite(site, 'grocery', horizon)).toBe(0);
      expect(getExactLensCountForSite(site, group, horizon)).toBe(0);
      expect(getExactLensCountForSite(site, leaf, horizon)).toBe(0);
    }
    expect(getExactLensCountForSite(site, 'all')).toBe(4);
    expect(getExactLensCountForSite(site, 'food,grocery')).toBe(4);
  });

  it('answers all covered zero measurements without requesting arrivals', () => {
    const queries: Partial<MetricQuery>[] = [
      { minutes: 7.5 }, { origin: 'point', minutes: 25 },
      { measure: 'nearest', minutes: 7.5 }, { measure: 'time_to_count', count: 3, minutes: 25 },
      { measure: 'gain', fromMinutes: 0.5, minutes: 10 }, { measure: 'ratio', minutes: 12.5 },
    ];
    for (const q of queries) expect(needsArrivalMetrics(site, { ...query, ...q })).toBe(false);
    expect(evaluate(queries[0])).toMatchObject({ status: 'known', value: 0 });
    expect(evaluate(queries[1])).toMatchObject({ status: 'known', value: 0 });
    expect(evaluate(queries[2])).toMatchObject({ status: 'not_reached', value: null, horizonMinutes: 7.5 });
    expect(evaluate(queries[3])).toMatchObject({ status: 'not_reached', horizonMinutes: 25 });
    expect(evaluate(queries[4])).toMatchObject({ status: 'known', value: 0 });
    expect(evaluate(queries[5])).toMatchObject({ status: 'unavailable', value: null });
    const capped = { ...site, valid_until_min: 5.5 };
    expect(evaluate({ minutes: 6 }, capped).status).toBe('unavailable');
    expect(evaluate({ measure: 'nearest', minutes: 25 }, capped)).toMatchObject({ status: 'not_reached', horizonMinutes: 5.5 });
    expect(getExactLensCountForSite(capped, 'grocery')).toBeNull();
  });

  it('adds zero domains to available legacy curves without losing exact values', () => {
    expect(evaluate({ lens: 'all', minutes: 7 })).toMatchObject({ value: 4, status: 'known' });
    expect(evaluate({ lens: 'food,transit.rail', measure: 'nearest' })).toMatchObject({ value: 1, resolutionMinutes: 1 });
    expect(evaluate({ lens: 'food,grocery', measure: 'ratio' })).toMatchObject({ value: 2, status: 'known' });
    expect(evaluate({ lens: 'all', measure: 'gain', fromMinutes: 0, minutes: 7 })).toMatchObject({ value: 4, status: 'known' });
    expect(evaluate({ lens: 'food,grocery', minutes: 7.5 }).status).toBe('unavailable');
    expect(needsArrivalMetrics(site, { ...query, lens: 'all', minutes: 7 })).toBe(false);
    expect(needsArrivalMetrics(site, { ...query, lens: 'all', measure: 'nearest' })).toBe(true);
    expect(needsArrivalMetrics(site, { ...query, lens: 'all', minutes: 7.5 })).toBe(true);
  });

  it('uses matching arrival bins for mixed lenses without requiring hashes for omitted zeros', () => {
    const groups: NormalizedGroupMetrics = {
      bySite: {}, populatedGroups: new Set(), fromRemote: true,
      arrivalMetrics: { status: 'ready', bySite: { [site.id]: {
        graph_hash: 'g', poi_hashes: { food: 'f' }, types: {
          [foodCode]: [[[1, 2], [2, 2]], [[2, 2]]],
          // Defensive: even an inconsistent in-memory sidecar may not make an omitted domain positive.
          [groceryCode]: [[[1, 99]], [[1, 99]]],
        },
      } } },
    };
    expect(evaluate({ lens: 'all', minutes: 0.5 }, site, groups)).toMatchObject({ value: 2 });
    expect(evaluate({ lens: 'all', measure: 'nearest' }, site, groups)).toMatchObject({ value: 0.5, resolutionMinutes: 0.5 });
    expect(evaluate({ lens: 'all', measure: 'time_to_count', count: 4 }, site, groups)).toMatchObject({ value: 1 });
    expect(evaluate({ lens: 'all', measure: 'ratio', minutes: 1 }, site, groups)).toMatchObject({ value: 2 });
    expect(evaluate({ lens: 'all', measure: 'gain', minutes: 1, fromMinutes: 0.5 }, site, groups)).toMatchObject({ value: 2 });
    expect(evaluate({ minutes: 0.5 }, site, groups)).toMatchObject({ value: 0 });
    expect(evaluate({ lens: 'all', minutes: 0.5 }, { ...site, graph_hash: 'stale' }, groups).status).toBe('unavailable');
  });
});
