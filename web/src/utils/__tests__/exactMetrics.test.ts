import { describe, expect, it } from 'vitest';
import { getExactLensCountForSite, getMetricValue, computeBubbleRatio, getEatsPer1k, rankingsExplorerMeasurement, getUsMapMetricOptionsForContext, getScatterOptionsForContext } from '../metrics';
import { getTypeByPath } from '../taxonomy';
import type { NormalizedGroupMetrics, SiteSummary } from '../../types/data';

const site = {
  id: 'fixture', ug_enrollment: 1000,
  border_10m_broad: 20, point_10m_broad: 5, border_15m_broad: 30,
  border_10m_strict: 12, point_10m_strict: 3,
  curve_border_broad_0_25: new Array(26).fill(20),
  curve_border_strict_0_25: new Array(26).fill(12),
} as SiteSummary;
const groups: NormalizedGroupMetrics = {
  bySite: { fixture: { 'food.boba': { border_10m: 0 } } },
  populatedGroups: new Set(['food.boba']),
  fromRemote: true,
};

describe('exact indexed accessibility measurements', () => {
  it('keeps a missing domain distinct from a recorded zero', () => {
    expect(getExactLensCountForSite(site, 'grocery')).toBeNull();
    expect(getMetricValue(site, 'point_10m_broad', 'grocery')).toBeNull();
    const recorded = { ...site, domain_10m: { grocery: [0, 0] } };
    expect(getExactLensCountForSite(recorded, 'grocery')).toBe(0);
    expect(getMetricValue(recorded, 'point_10m_broad', 'grocery')).toBe(0);
  });

  it('does not substitute a boundary count for a missing point or lunch count', () => {
    expect(getExactLensCountForSite(site, 'food.boba', 'border_10m', groups)).toBe(0);
    expect(getExactLensCountForSite(site, 'food.boba', 'point_10m', groups)).toBeNull();
    expect(getExactLensCountForSite(site, 'food.boba', 'border_15m', groups)).toBeNull();
    expect(getExactLensCountForSite(site, 'food.boba', 'lunch_bell', groups)).toBeNull();
    expect(getExactLensCountForSite(site, 'food', 'lunch_bell')).toBeNull();
  });

  it('supports exact unions without treating incomplete coverage as zero', () => {
    expect(getExactLensCountForSite(site, 'food,grocery')).toBeNull();
    expect(getExactLensCountForSite({ ...site, domain_10m: { grocery: [4, 2] } }, 'food,grocery')).toBe(24);
    expect(getExactLensCountForSite(site, 'food.drinks_sweet')).toBe(8);
    expect(computeBubbleRatio(site, 'grocery')).toBeNull();
    expect(getEatsPer1k(site, 'border', 'grocery')).toBeNull();
  });

  it('recognizes sparse leaf zeros only for a site covered by a loaded shard', () => {
    const type = 'food.meals.ramen_noodles';
    const code = getTypeByPath(type)!.code;
    const loaded: NormalizedGroupMetrics = {
      ...groups,
      typeMetrics: { status: 'ready', bySite: { fixture: { [code]: [3, 1, 5, 4] }, empty: {} } },
    };
    expect(getExactLensCountForSite(site, type, 'point_10m', loaded)).toBe(1);
    expect(getExactLensCountForSite({ ...site, id: 'empty' }, type, 'point_10m', loaded)).toBe(0);
    expect(getExactLensCountForSite({ ...site, id: 'missing' }, type, 'point_10m', loaded)).toBeNull();
  });

  it('rejects unsupported horizons rather than interpolating past coverage', () => {
    expect(getExactLensCountForSite({ ...site, valid_until_min: 11 }, 'food', 'border_15m')).toBeNull();
    expect(getExactLensCountForSite({ ...site, valid_until_min: 11 }, 'food', 'border_10m')).toBe(20);
  });

  it('uses the exact selected horizon for the primary map and scatter metric across leaf lenses', () => {
    const type = 'food.meals.ramen_noodles';
    const code = getTypeByPath(type)!.code;
    const loaded: NormalizedGroupMetrics = {
      ...groups,
      typeMetrics: { status: 'ready', bySite: { fixture: { [code]: [3, 1, 5, 4] } } },
    };
    const ctx = { rank: null, enrollment: null, per1k: false };
    expect(getMetricValue(site, 'border_10m_broad', type, loaded, false, 'border_15m')).toBe(5);
    expect(getMetricValue(site, 'border_10m_broad', type, loaded, false, 'point_10m')).toBe(1);
    expect(getMetricValue(site, 'border_10m_broad', type, loaded, true, 'lunch_bell')).toBe(4);
    expect(getMetricValue(site, 'boundary_10m', type, loaded, false, 'point_10m')).toBe(3);
    expect(getMetricValue(site, 'point_10m_broad', type, loaded, false, 'border_15m')).toBe(1);
    expect(getMetricValue({ ...site, valid_until_min: 10 }, 'border_10m_broad', type, loaded, false, 'border_15m')).toBeNull();
    expect(getUsMapMetricOptionsForContext('Ramen', ctx, false, 'point_10m')[0].label).toContain('10 min main point');
    expect(getScatterOptionsForContext('Ramen', ctx, false, 'border_15m').yOptions[0].label).toContain('15 min boundary');
  });

  it('opens the matching primary origin and duration, including the lunch preset', () => {
    expect(rankingsExplorerMeasurement('border_10m')).toEqual({ originId: 'border:__first__', walkMins: 10, lunchMode: false });
    expect(rankingsExplorerMeasurement('border_15m')).toEqual({ originId: 'border:__first__', walkMins: 15, lunchMode: false });
    expect(rankingsExplorerMeasurement('point_10m')).toEqual({ originId: 'point:__first__', walkMins: 10, lunchMode: false });
    expect(rankingsExplorerMeasurement('lunch_bell')).toEqual({ originId: 'border:__first__', walkMins: 12.5, lunchMode: true });
  });
});
