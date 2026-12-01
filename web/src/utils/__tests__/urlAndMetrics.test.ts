import { describe, expect, it } from 'vitest';
import {
  buildUrlSearch,
  formatCustomOriginId,
  parseCustomOriginCoords,
  parseUrlState,
  resolveAvailableSiteId,
  toggleCompareSelection,
} from '../urlState';
import {
  computeBubbleRatio,
  computeLogTicks,
  formatBubbleRatio,
  getEatsPer1k,
  getLensCountForSite,
  getMetricValue,
  matchesCohort,
  getLensDataStatus,
  projectScaleValue,
} from '../metrics';
import {
  normalizeGroupMetricsPayload,
} from '../../services/siteLoader';
import { getLensDescriptor, getTypeByCode } from '../taxonomy';
import type { SiteSummary } from '../../types/data';

const MOCK_SITE: SiteSummary = {
  id: 'uc_berkeley',
  name: 'UC Berkeley',
  short_name: 'UC Berkeley',
  city: 'Berkeley',
  state: 'CA',
  lat: 37.87206,
  lon: -122.2585,
  group: 'UC / Top 50',
  usnews_rank: 17,
  primary_border_label: 'Central Academic Campus Border',
  primary_point_label: 'Sather Gate / Sproul',
  border_5m_broad: 401,
  border_10m_broad: 496,
  border_10m_strict: 314,
  border_15m_broad: 554,
  point_5m_broad: 105,
  point_10m_broad: 250,
  point_10m_strict: 158,
  point_15m_broad: 429,
  border_crow810_broad: 530,
  point_crow810_broad: 354,
  border_barrier_lost: 34,
  point_barrier_lost: 104,
  indie_pct_10m: 94,
  total_pool_pois: 1036,
  curve_border_broad_0_25: new Array(26).fill(496),
  curve_point_broad_0_25: new Array(26).fill(250),
  curve_border_strict_0_25: new Array(26).fill(314),
  curve_point_strict_0_25: new Array(26).fill(158),
  ug_enrollment: 33078,
  control: 'Public',
  border_10m_per_1k: 15.0,
  point_10m_per_1k: 7.6,
};

const GROUP_METRICS = normalizeGroupMetricsPayload({
  uc_berkeley: { 'food.boba': [70, 36, 82, 75] },
});

describe('urlState v3 clean URL grammar & round-trips', () => {
  it('persists supported exact rankings horizons across views and keeps independent scatter axes', () => {
    const point = parseUrlState('?view=rankings&rhorizon=point_10m');
    expect(point.rankingsHorizon).toBe('point_10m');
    expect(point.rankingsX).toBe('boundary_10m');
    expect(parseUrlState(buildUrlSearch({ ...point, view: 'map' })).rankingsHorizon).toBe('point_10m');
    const explicit = { ...point, rankingsX: 'point_10m_broad' as const };
    expect(parseUrlState(buildUrlSearch(explicit))).toEqual(explicit);
    const boundary = parseUrlState('?view=rankings&rhorizon=border_15m&mmetric=boundary_10m');
    expect(boundary.rankingsHorizon).toBe('border_15m');
    expect(parseUrlState(buildUrlSearch(boundary))).toEqual(boundary);
    expect(parseUrlState('?rhorizon=point_15m').rankingsHorizon).toBe('border_10m');
  });
  it('preserves the linked rankings workspace across view switches and shared URLs', () => {
    const ranked = parseUrlState('?view=rankings&col=tech_campuses&rlayout=visual&rsel=googleplex&rq=google&studio=scatter');
    expect(ranked.rankingsLayout).toBe('visual');
    expect(ranked.rankingsSelectedSite).toBe('googleplex');
    expect(ranked.rankingsQuery).toBe('google');
    const map = { ...ranked, view: 'map' as const, siteId: 'googleplex', originId: '' };
    expect(parseUrlState(buildUrlSearch(map))).toEqual(map);
    expect(parseUrlState('?rlayout=invalid&rsel=bad%20id').rankingsLayout).toBe('auto');
    expect(parseUrlState('?rlayout=invalid&rsel=bad%20id').rankingsSelectedSite).toBeNull();
  });
  it('starts without selected places and preserves explicit empty and single-site compare links', () => {
    expect(parseUrlState('').compareIds).toEqual([]);
    expect(parseUrlState('?view=compare').compareIds).toEqual([]);
    const empty = parseUrlState('?view=compare&compare=');
    expect(empty.compareIds).toEqual([]);
    expect(buildUrlSearch(empty)).toBe('?view=compare&compare=');
    expect(parseUrlState(buildUrlSearch(empty))).toEqual(empty);
    const single = parseUrlState('?view=compare&compare=stanford');
    expect(single.compareIds).toEqual(['stanford']);
    expect(parseUrlState(buildUrlSearch(single))).toEqual(single);
    for (const view of ['map', 'rankings', 'compare'] as const) {
      const state = { ...single, view };
      expect(parseUrlState(buildUrlSearch(state)).compareIds).toEqual(['stanford']);
      expect(parseUrlState(buildUrlSearch({ ...state, compareIds: [] })).compareIds).toEqual([]);
    }
  });

  it('supports removal of the last place and rejects a fifth addition without eviction', () => {
    const four = ['uc_berkeley', 'nyu', 'stanford', 'uop'];
    expect(toggleCompareSelection(four, 'mit')).toBe(four);
    expect(toggleCompareSelection(four, 'nyu')).toEqual(['uc_berkeley', 'stanford', 'uop']);
    expect(toggleCompareSelection([], 'mit')).toEqual(['mit']);
    expect(toggleCompareSelection(['mit'], 'mit')).toEqual([]);
    expect(parseUrlState('?view=compare&compare=NYU,nyu,mit,stanford,uop,harvard').compareIds)
      .toEqual(['nyu', 'mit', 'stanford', 'uop']);
  });

  it('preserves map, rankings and compare settings across views in shared URLs', () => {
    const state = parseUrlState(
      '?view=map&site=stanford&origin=custom:37.42,-122.16&mins=12&lunch=1&break=45&dwell=10&col=universities&slice=top50&state=CA&studio=scatter&rx=ug_enrollment&rlunch=1&compare=stanford,mit&corigin=point&cscale=log&cview=maps&cmins=15',
    );
    for (const view of ['rankings', 'compare', 'map'] as const) {
      expect(parseUrlState(buildUrlSearch({ ...state, view }))).toEqual({ ...state, view });
    }
  });

  it('round-trips spatial compare mode and its independent walking budget', () => {
    const spatial = parseUrlState(
      '?view=compare&compare=apple_park,googleplex&cview=maps&cmins=15&corigin=point',
    );
    expect(spatial.compareMode).toBe('maps');
    expect(spatial.compareWalkMins).toBe(15);
    expect(spatial.walkMins).toBe(10);
    expect(parseUrlState(buildUrlSearch(spatial))).toEqual(spatial);

    const defaults = parseUrlState('?view=compare&compare=apple_park,googleplex');
    expect(defaults.compareMode).toBe('curves');
    expect(defaults.compareWalkMins).toBe(10);
    expect(buildUrlSearch(defaults)).not.toContain('cview=');
    expect(buildUrlSearch(defaults)).not.toContain('cmins=');
  });

  it('omits default col=universities, slice=all, and lens=food from query string and round-trips cleanly', () => {
    const parsed = parseUrlState(
      '?view=map&site=uc_berkeley&origin=point:sather_gate&mins=10',
    );
    expect(parsed.view).toBe('map');
    expect(parsed.collection).toBe('universities');
    expect(parsed.slice).toBe('all');
    expect(parsed.lens).toBe('food');
    expect(parsed.catMode).toBe('broad');

    const rebuilt = buildUrlSearch(parsed);
    expect(rebuilt).toBe(
      '?view=map&site=uc_berkeley&origin=point%3Asather_gate&mins=10',
    );
    expect(rebuilt).not.toContain('col=');
    expect(rebuilt).not.toContain('slice=');
    expect(rebuilt).not.toContain('lens=');
    expect(parseUrlState(rebuilt)).toEqual(parsed);
  });

  it('round-trips ?view=rankings&col=universities&slice=big_ten&lens=food.boba cleanly', () => {
    const parsed = parseUrlState(
      '?view=rankings&col=universities&slice=big_ten&lens=food.boba',
    );
    expect(parsed.view).toBe('rankings');
    expect(parsed.collection).toBe('universities');
    expect(parsed.slice).toBe('big_ten');
    expect(parsed.lens).toBe('food.boba');
    expect(parsed.catMode).toBe('sweet');

    const rebuilt = buildUrlSearch(parsed);
    expect(rebuilt).toBe('?view=rankings&slice=big_ten&lens=food.boba');
    expect(parseUrlState(rebuilt)).toEqual(parsed);
  });

  it('round-trips ?view=rankings&col=liberal_arts&slice=nescac&lens=grocery.supermarket cleanly', () => {
    const parsed = parseUrlState(
      '?view=rankings&col=liberal_arts&slice=nescac&lens=grocery.supermarket',
    );
    expect(parsed.view).toBe('rankings');
    expect(parsed.collection).toBe('liberal_arts');
    expect(parsed.slice).toBe('nescac');
    expect(parsed.lens).toBe('grocery.supermarket');
    expect(parsed.catMode).toBe('broad');

    const rebuilt = buildUrlSearch(parsed);
    expect(rebuilt).toBe(
      '?view=rankings&col=liberal_arts&slice=nescac&lens=grocery.supermarket',
    );
    expect(parseUrlState(rebuilt)).toEqual(parsed);
  });

  it('round-trips hs_bay_area regional, lunch-bell, sf, and district_smuhsd -> smuhsd slices cleanly', () => {
    const peninsulaLunch = parseUrlState(
      '?view=rankings&col=hs_bay_area&slice=peninsula&lunch=1',
    );
    expect(peninsulaLunch.view).toBe('rankings');
    expect(peninsulaLunch.collection).toBe('hs_bay_area');
    expect(peninsulaLunch.slice).toBe('peninsula');
    expect(peninsulaLunch.rankingsLunchBell).toBe(true);
    expect(peninsulaLunch.lunchMode).toBe(false);
    expect(peninsulaLunch.rankingsCohort).toBe('hs');
    const rebuiltPeninsula = buildUrlSearch(peninsulaLunch);
    expect(rebuiltPeninsula).toBe(
      '?view=rankings&col=hs_bay_area&slice=peninsula&lunch=1',
    );
    expect(parseUrlState(rebuiltPeninsula)).toEqual(peninsulaLunch);

    const sfSlice = parseUrlState('?col=hs_bay_area&slice=sf');
    expect(sfSlice.collection).toBe('hs_bay_area');
    expect(sfSlice.slice).toBe('sf');
    expect(parseUrlState(buildUrlSearch(sfSlice))).toEqual(sfSlice);

    const distSmuhsd = parseUrlState(
      '?col=hs_bay_area&slice=district_smuhsd',
    );
    expect(distSmuhsd.collection).toBe('hs_bay_area');
    expect(distSmuhsd.slice).toBe('smuhsd');
    const rebuiltSmuhsd = buildUrlSearch(distSmuhsd);
    expect(rebuiltSmuhsd).toContain('col=hs_bay_area');
    expect(rebuiltSmuhsd).toContain('slice=smuhsd');
    expect(rebuiltSmuhsd).not.toContain('district_smuhsd');
    expect(parseUrlState(rebuiltSmuhsd)).toEqual(distSmuhsd);
  });

  it('round-trips ?view=map&site=uc_berkeley&origin=point:sather_gate&mins=10&lens=food.coffee cleanly', () => {
    const parsed = parseUrlState(
      '?view=map&site=uc_berkeley&origin=point:sather_gate&mins=10&lens=food.coffee',
    );
    expect(parsed.view).toBe('map');
    expect(parsed.siteId).toBe('uc_berkeley');
    expect(parsed.originId).toBe('point:sather_gate');
    expect(parsed.walkMins).toBe(10);
    expect(parsed.lens).toBe('food.coffee');
    expect(parsed.catMode).toBe('sweet');

    const rebuilt = buildUrlSearch(parsed);
    expect(rebuilt).toBe(
      '?view=map&lens=food.coffee&site=uc_berkeley&origin=point%3Asather_gate&mins=10',
    );
    expect(parseUrlState(rebuilt)).toEqual(parsed);
  });

  it('preserves 100% legacy v2 URL backward compatibility (?cat=, ?ccat=, ?cohort=)', () => {
    const catBroad = parseUrlState('?view=map&site=uc_berkeley&cat=broad');
    expect(catBroad.lens).toBe('food');
    expect(catBroad.catMode).toBe('broad');

    const catStrict = parseUrlState('?view=map&site=uc_berkeley&cat=strict');
    expect(catStrict.lens).toBe('food.meals');
    expect(catStrict.catMode).toBe('strict');

    const catSweet = parseUrlState('?view=map&site=uc_berkeley&cat=sweet');
    expect(catSweet.lens).toBe('food.coffee,food.boba,food.sweet');
    expect(catSweet.catMode).toBe('sweet');

    const ccatStrict = parseUrlState(
      '?view=compare&compare=uc_berkeley,nyu&ccat=strict',
    );
    expect(ccatStrict.view).toBe('compare');
    expect(ccatStrict.compareIds).toEqual(['uc_berkeley', 'nyu']);
    expect(ccatStrict.lens).toBe('food.meals');
    expect(ccatStrict.catMode).toBe('strict');

    const cohortUc = parseUrlState('?view=rankings&cohort=uc');
    expect(cohortUc.collection).toBe('universities');
    expect(cohortUc.slice).toBe('uc_system');
    expect(cohortUc.rankingsCohort).toBe('uc');

    const cohortHs = parseUrlState('?view=rankings&cohort=hs');
    expect(cohortHs.collection).toBe('hs_bay_area');
    expect(cohortHs.slice).toBe('all');
    expect(cohortHs.rankingsCohort).toBe('hs');
  });

  it('round-trips custom dropped pin coordinates, scatter scale params, and 4-slug campus aliases', () => {
    const pinId = formatCustomOriginId(42.44721, -76.48319);
    expect(parseCustomOriginCoords(pinId)).toEqual({
      lat: 42.44721,
      lon: -76.48319,
    });
    expect(parseCustomOriginCoords('custom:999,0')).toBeNull();

    const rkState = parseUrlState(
      '?view=rankings&cohort=uc&state=ca&studio=scatter&rx=ug_enrollment&ry=border_10m_strict&rscale=log&sort=indie_pct_10m&asc=1',
    );
    expect(rkState.rankingsCohort).toBe('uc');
    expect(rkState.slice).toBe('uc_system');
    expect(rkState.rankingsState).toBe('CA');
    expect(rkState.rankingsStudio).toBe('scatter');
    expect(rkState.rankingsX).toBe('ug_enrollment');
    expect(rkState.rankingsY).toBe('border_10m_strict');
    expect(rkState.rankingsScale).toBe('log');
    expect(rkState.rankingsSort).toBe('indie_pct_10m');
    expect(rkState.rankingsSortAsc).toBe(true);
    expect(parseUrlState(buildUrlSearch(rkState))).toEqual(rkState);

    const beforeRename = new Set([
      'valparaiso',
      'catholic_seton',
      'pacific_lu',
      'utk_chatt',
    ]);
    expect(resolveAvailableSiteId('drake', beforeRename)).toBe('valparaiso');
    expect(resolveAvailableSiteId('wvu', beforeRename)).toBe('utk_chatt');

    const afterRename = new Set(['drake', 'belmont', 'butler', 'wvu']);
    expect(resolveAvailableSiteId('valparaiso', afterRename)).toBe('drake');
    expect(resolveAvailableSiteId('pacific_lu', afterRename)).toBe('butler');
  });
});

describe('metrics, lens resolution & cohort filters', () => {
  it('matches UC, Top 50, Top 200, and Public cohorts accurately', () => {
    expect(matchesCohort(MOCK_SITE, 'uc')).toBe(true);
    expect(matchesCohort(MOCK_SITE, 'top50')).toBe(true);
    expect(matchesCohort(MOCK_SITE, 'top200')).toBe(true);
    expect(matchesCohort(MOCK_SITE, 'public')).toBe(true);
    expect(matchesCohort(MOCK_SITE, 'private')).toBe(false);
    expect(matchesCohort(MOCK_SITE, 'hs')).toBe(false);
  });

  it('never rolls a leaf type up to its group: the lens stays a type and its data status says what is missing', () => {
    expect(getLensDescriptor('food.meals.ramen_noodles').level).toBe('type');
    expect(getLensDescriptor('food.meals.ramen_noodles').path).toBe(
      'food.meals.ramen_noodles',
    );
    const bobaLeafPath = getTypeByCode(150)!.path;
    expect(bobaLeafPath.startsWith('food.boba.')).toBe(true);
    expect(getLensDescriptor(bobaLeafPath).groupPath).toBe('food.boba');
    // Without metrics_types the type's national count is not the group's count.
    expect(getLensDataStatus(bobaLeafPath, GROUP_METRICS)).toBe('loading');
    expect(
      getLensCountForSite(MOCK_SITE, bobaLeafPath, 'border_10m', GROUP_METRICS),
    ).toBe(0);
    expect(getLensDataStatus('food.boba', GROUP_METRICS)).toBe('ready');
  });

  it('evaluates getLensCountForSite, getEatsPer1k, and computeBubbleRatio across food, food.meals, food.drinks_sweet, food.boba, and custom domain_10m/groupMetrics', () => {
    // 1. `food` (broad)
    expect(getLensCountForSite(MOCK_SITE, 'food', 'border_10m')).toBe(496);
    expect(getLensCountForSite(MOCK_SITE, 'food', 'point_10m')).toBe(250);
    expect(getLensCountForSite(MOCK_SITE, 'food', 'border_15m')).toBe(554);
    expect(getEatsPer1k(MOCK_SITE, 'border', 'food')).toBe(15.0);
    expect(getEatsPer1k(MOCK_SITE, 'point', 'food')).toBe(7.6);
    expect(computeBubbleRatio(MOCK_SITE, 'food')).toBeCloseTo(496 / 250, 5);
    expect(formatBubbleRatio(MOCK_SITE, 'food')).toBe('2.0×');

    // 2. `food.meals` (strict)
    expect(getLensCountForSite(MOCK_SITE, 'food.meals', 'border_10m')).toBe(314);
    expect(getLensCountForSite(MOCK_SITE, 'food.meals', 'point_10m')).toBe(158);
    expect(getEatsPer1k(MOCK_SITE, 'border', 'food.meals')).toBe(
      Math.round(((314 * 1000) / 33078) * 10) / 10,
    );
    expect(computeBubbleRatio(MOCK_SITE, 'food.meals')).toBeCloseTo(
      314 / 158,
      5,
    );

    // 3. `food.drinks_sweet` (`broad - strict`)
    expect(
      getLensCountForSite(MOCK_SITE, 'food.drinks_sweet', 'border_10m'),
    ).toBe(496 - 314);
    expect(
      getLensCountForSite(MOCK_SITE, 'food.drinks_sweet', 'point_10m'),
    ).toBe(250 - 158);
    expect(getEatsPer1k(MOCK_SITE, 'border', 'food.drinks_sweet')).toBe(
      Math.round(((182 * 1000) / 33078) * 10) / 10,
    );
    expect(computeBubbleRatio(MOCK_SITE, 'food.drinks_sweet')).toBeCloseTo(
      182 / 92,
      5,
    );

    // 4. `food.boba` via GROUP_METRICS
    const embeddedBoba =
      GROUP_METRICS.bySite.uc_berkeley?.['food.boba'];
    expect(embeddedBoba).toBeDefined();
    expect(
      getLensCountForSite(
        MOCK_SITE,
        'food.boba',
        'border_10m',
        GROUP_METRICS,
      ),
    ).toBe(embeddedBoba!.border_10m);
    expect(
      getEatsPer1k(MOCK_SITE, 'border', 'food.boba', GROUP_METRICS),
    ).toBe(
      Math.round(((embeddedBoba!.border_10m * 1000) / 33078) * 10) / 10,
    );

    // 5. Custom `domain_10m` and custom `groupMetrics` overrides
    const customGm = normalizeGroupMetricsPayload({
      uc_berkeley: {
        'food.boba': [45, 25, 55, 50],
        'grocery.supermarket': [12, 4, 18, 14],
      },
    });
    const v3Site: SiteSummary = {
      ...MOCK_SITE,
      domain_10m: {
        food: { border_10m: 510, point_10m: 255, border_15m: 580, lunch_bell: 530 },
        grocery: { border_10m: 28, point_10m: 10, border_15m: 38, lunch_bell: 31 },
      },
    };
    expect(getLensCountForSite(v3Site, 'food', 'border_10m', customGm)).toBe(510);
    expect(getLensCountForSite(v3Site, 'food', 'lunch_bell', customGm)).toBe(530);
    expect(getLensCountForSite(v3Site, 'grocery', 'border_10m', customGm)).toBe(
      28,
    );
    expect(getLensCountForSite(v3Site, 'grocery', 'point_10m', customGm)).toBe(
      10,
    );
    expect(
      getLensCountForSite(v3Site, 'food.boba', 'border_10m', customGm),
    ).toBe(45);
    expect(
      getLensCountForSite(v3Site, 'food.boba', 'lunch_bell', customGm),
    ).toBe(50);
    expect(computeBubbleRatio(v3Site, 'food.boba', customGm)).toBeCloseTo(
      45 / 25,
      5,
    );
    expect(computeBubbleRatio(v3Site, 'grocery.supermarket', customGm)).toBe(3);

    // Zero enrollment returns null per-1k rate
    expect(getEatsPer1k({ ...MOCK_SITE, ug_enrollment: 0 }, 'border', 'food')).toBeNull();
  });

  it('accurately resolves array domain_10m, curve-based 15m/lunch, and 4-tuple group metrics without group-sum overcounting', () => {
    // 1. Group metrics with 4-tuple [b10, p10, b15, lunch]
    const gm = normalizeGroupMetricsPayload({
      galileo_hs: {
        'grocery.supermarket': [3, 1, 5, 4],
        'grocery.convenience': [6, 2, 9, 7],
        'grocery.specialty': [2, 1, 4, 3],
      },
    });
    const parsedSuper = gm.bySite.galileo_hs?.['grocery.supermarket'];
    expect(parsedSuper?.border_10m).toBe(3);
    expect(parsedSuper?.point_10m).toBe(1);
    expect(parsedSuper?.border_15m).toBe(5);
    expect(parsedSuper?.lunch_bell).toBe(4);

    // Site with array domain_10m and domain_curves_border (consistent with pipeline release)
    const curveGrocery = new Array(26).fill(0);
    curveGrocery[10] = 11;
    curveGrocery[12] = 15;
    curveGrocery[15] = 18;
    curveGrocery[25] = 22;

    const galileoSite: SiteSummary = {
      ...MOCK_SITE,
      id: 'galileo_hs',
      domain_10m: {
        grocery: [11, 4], // array format [border_10m, point_10m]
      },
      domain_curves_border: {
        grocery: curveGrocery,
      },
    };

    // 2. Non-food domain lens reads from array domain_10m instead of falling back to group sum
    // Sum of groups would be 3 + 6 + 2 = 11 for b10, but if groups had secondary t2 overlap it would overcount.
    // Here domain_10m must directly yield 11 for border_10m and 4 for point_10m.
    expect(getLensCountForSite(galileoSite, 'grocery', 'border_10m', gm)).toBe(11);
    expect(getLensCountForSite(galileoSite, 'grocery', 'point_10m', gm)).toBe(4);

    // 3. Curve-based border_15m (index 15) and lunch_bell (index 12) for domain lens
    expect(getLensCountForSite(galileoSite, 'grocery', 'border_15m', gm)).toBe(18);
    // With every group's exact 12.5 min lunch count available, the domain is their sum (supermarket 4, convenience 7, specialty 3)
    expect(getLensCountForSite(galileoSite, 'grocery', 'lunch_bell', gm)).toBe(4 + 7 + 3);
    // Without group metrics the whole-minute index curve (12 min) is the best available value
    expect(getLensCountForSite(galileoSite, 'grocery', 'lunch_bell')).toBe(15);

    // 4. 4-tuple group metrics: 15m Border column uses index 2 (b15) instead of repeating 10m!
    expect(getLensCountForSite(galileoSite, 'grocery.supermarket', 'border_10m', gm)).toBe(3);
    expect(getLensCountForSite(galileoSite, 'grocery.supermarket', 'border_15m', gm)).toBe(5);
    expect(getLensCountForSite(galileoSite, 'grocery.supermarket', 'lunch_bell', gm)).toBe(4);

    // 5. Group-sum fallback is preserved when domain_10m is completely absent
    const siteNoDomain10m: SiteSummary = {
      ...MOCK_SITE,
      id: 'galileo_hs',
      domain_10m: undefined,
    };
    expect(getLensCountForSite(siteNoDomain10m, 'grocery', 'border_10m', gm)).toBe(3 + 6 + 2);
  });

  it('handles zero-center bubble ratios, strict meal metric lookups, and log10(v + 1) ticks safely', () => {
    expect(getMetricValue(MOCK_SITE, 'border_10m_strict')).toBe(314);
    expect(getMetricValue(MOCK_SITE, 'point_10m_strict')).toBe(158);

    const zeroCenter = { ...MOCK_SITE, point_10m_broad: 0 };
    expect(computeBubbleRatio(zeroCenter)).toBe(Infinity);
    expect(formatBubbleRatio(zeroCenter)).toBe('∞');

    const bothZero = { ...MOCK_SITE, border_10m_broad: 0, point_10m_broad: 0 };
    expect(computeBubbleRatio(bothZero)).toBeNull();
    expect(formatBubbleRatio(bothZero)).toBe('—');

    expect(projectScaleValue(50, 'linear')).toBe(50);
    expect(projectScaleValue(0, 'log')).toBe(0);
    expect(projectScaleValue(99, 'log')).toBeCloseTo(2, 6);

    const smallTicks = computeLogTicks(3);
    expect(smallTicks).toEqual([0, 2, 5]);

    const ticks = computeLogTicks(2716);
    expect(ticks[0]).toBe(0);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(2716);
  });
});
