import { describe, expect, it } from 'vitest';
import type { NormalizedGroupMetrics, SiteSummary } from '../../types/data';
import { buildMix, peerStats, typicalGroupShares } from '../insights';
import { getGroupByPath } from '../taxonomy';

const codeOf = (path: string) => [...getGroupByPath(path)!.codes][0];

const foodGroups = (meals: number, coffee: number, boba: number, sweet: number) => ({
  'food.meals': { border_10m: meals },
  'food.coffee': { border_10m: coffee },
  'food.boba': { border_10m: boba },
  'food.sweet': { border_10m: sweet },
});

describe('insights mix', () => {
  const groups = {
    bySite: {
      a: foodGroups(80, 10, 2, 8),
      b: foodGroups(70, 20, 2, 8),
      c: foodGroups(75, 15, 2, 8),
      tiny: foodGroups(5, 0, 0, 0),
    },
  } as unknown as NormalizedGroupMetrics;

  it('takes the median share among peers with enough places', () => {
    const typical = typicalGroupShares(['a', 'b', 'c', 'tiny'], groups);
    expect(typical.get('food.coffee')).toBeCloseTo(0.15);
    expect(typical.get('food.boba')).toBeCloseTo(0.02);
  });

  it('marks groups well above or below the typical share', () => {
    const typical = typicalGroupShares(['a', 'b', 'c'], groups);
    const counts = new Map<number, number>([
      [codeOf('food.meals'), 80], [codeOf('food.coffee'), 0], [codeOf('food.boba'), 12], [codeOf('food.sweet'), 8],
    ]);
    const [food] = buildMix(counts, new Set(['food']), typical);
    const note = (path: string) => food.groups.find(g => g.path === path)!.note;
    expect(food.total).toBe(100);
    expect(note('food.boba')).toBe('6× typical');
    expect(note('food.coffee')).toBe('none here');
    expect(note('food.meals')).toBeNull();
  });

  it('only lists domains whose places are loaded', () => {
    expect(buildMix(new Map(), new Set(['food']), new Map()).map(d => d.domain)).toEqual(['food']);
  });
});

describe('insights peers', () => {
  const site = (id: string, n: number): SiteSummary => ({
    id, collection: 'col', graph_hash: 'g', poi_hashes: { food: 'f' }, valid_until_min: 25,
    domain_curves_border: { food: Array.from({ length: 26 }, (_, m) => m * n) },
  } as unknown as SiteSummary);
  const sites = [1, 2, 3, 4, 5, 6].map(n => site(`s${n}`, n));

  it('places the site among its collection for the same count', () => {
    const stats = peerStats(sites, sites[4], 'col', 'food', 'boundary', 10, null)!;
    expect(stats.value).toBe(50);
    expect(stats.values).toHaveLength(6);
    expect(stats.aheadOf).toBeCloseTo(4 / 5);
    expect(stats.median).toBe(35);
  });

  it('needs enough peers to compare', () => {
    expect(peerStats(sites.slice(0, 3), sites[0], 'col', 'food', 'boundary', 10, null)).toBeNull();
  });
});
