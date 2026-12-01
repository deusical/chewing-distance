import { describe, expect, it } from 'vitest';
import {
  evaluatePois,
  indexSiteGraph,
  resolveOrigin,
  runDijkstra,
} from '../../engine/router';
import {
  fetchTypeMetrics,
  normalizeGroupMetricsPayload,
  normalizeTypeMetricsPayload,
  __resetSiteLoaderCachesForTests,
} from '../../services/siteLoader';
import {
  addDomain,
  getSelectedDomains,
  getSelectionState,
  getGroupSelectionState,
  getTypeSelectionState,
  isDefaultLens,
  removeToken,
  replaceWithDomain,
  selectDomain,
  toggleDomain,
  toggleGroup,
  toggleType,
} from '../lensSelection';
import {
  getLensCountForSite,
  getLensDataStatus,
  lensNeedsTypeMetrics,
  type MetricHorizon,
} from '../metrics';
import {
  getDomainById,
  getGroupByPath,
  getLensDescriptor,
  getTypeByCode,
  lensToLegacyCatMode,
  normalizeLens,
  parseLensCodes,
  poiMatchesLens,
} from '../taxonomy';
import { buildUrlSearch, parseUrlState } from '../urlState';
import type {
  NormalizedGroupMetrics,
  PoiRecord,
  RawSiteBundle,
  SiteSummary,
  TypeMetricsState,
} from '../../types/data';

const RAMEN = 'food.meals.ramen_noodles';
const PHO = 'food.meals.vietnamese';
const BOBA = 'food.boba.bubble_tea';
const PHARMACY = 'health.pharmacy.pharmacy_drugstore';
const SUPERMARKET = 'grocery.supermarket.supermarket';

describe('normalizeLens: canonical selection grammar', () => {
  it('keeps every existing single lens value unchanged', () => {
    for (const lens of [
      'food',
      'food.meals',
      'food.coffee',
      'food.boba',
      'food.sweet',
      'grocery',
      'grocery.supermarket',
      'health.pharmacy',
      RAMEN,
      'all',
    ]) {
      expect(normalizeLens(lens)).toBe(lens);
    }
  });

  it('rewrites legacy aliases to canonical tokens', () => {
    expect(normalizeLens('broad')).toBe('food');
    expect(normalizeLens('strict')).toBe('food.meals');
    expect(normalizeLens('sweet')).toBe('food.coffee,food.boba,food.sweet');
    expect(normalizeLens('food.drinks_sweet')).toBe(
      'food.coffee,food.boba,food.sweet',
    );
    expect(normalizeLens('*')).toBe('all');
    expect(normalizeLens('')).toBe('food');
    expect(normalizeLens(null)).toBe('food');
    expect(normalizeLens('not.a.lens')).toBe('food');
  });

  it('accepts comma and legacy pipe lists, drops unknown tokens, de-duplicates and orders canonically', () => {
    expect(normalizeLens(`${PHO},${RAMEN}`)).toBe(`${RAMEN},${PHO}`);
    expect(normalizeLens(`${RAMEN}|${PHO}`)).toBe(`${RAMEN},${PHO}`);
    expect(normalizeLens(`${RAMEN},nope,${RAMEN}`)).toBe(RAMEN);
    // A group with a single type (pharmacies) is the same set as the type, so it collapses to the group.
    expect(normalizeLens(` ${PHARMACY} , ${RAMEN} `)).toBe(
      `${RAMEN},health.pharmacy`,
    );
  });

  it('drops tokens already covered by a selected group or domain', () => {
    expect(normalizeLens(`food.meals,${RAMEN}`)).toBe('food.meals');
    expect(normalizeLens(`food,food.boba,${RAMEN}`)).toBe('food');
    expect(normalizeLens(`grocery,${SUPERMARKET},${RAMEN}`)).toBe(
      `${RAMEN},grocery`,
    );
  });

  it('collapses complete sets upwards (all types -> group, all groups -> domain, all domains -> all)', () => {
    const meals = getGroupByPath('food.meals')!;
    expect(normalizeLens(meals.types.map((t) => t.path).join(','))).toBe(
      'food.meals',
    );
    expect(normalizeLens('food.meals,food.coffee,food.boba,food.sweet')).toBe(
      'food',
    );
    expect(normalizeLens('fitness.gym')).toBe('fitness');
    expect(
      normalizeLens(
        'food,grocery,health,transit,third_places,fitness,essentials',
      ),
    ).toBe('all');
    expect(normalizeLens(`all,${RAMEN}`)).toBe('all');
  });

  it('is idempotent', () => {
    for (const raw of [
      `${PHO},${RAMEN},grocery,${PHARMACY}`,
      'sweet',
      `food.meals,${RAMEN}`,
    ]) {
      const once = normalizeLens(raw);
      expect(normalizeLens(once)).toBe(once);
    }
  });

  it('compiles any union to the exact union of its leaf codes', () => {
    expect([...parseLensCodes(`${RAMEN},${PHO}`)]).toEqual([113, 117]);
    expect(parseLensCodes('food.boba,food.coffee')).toEqual(
      new Set([...parseLensCodes('food.boba'), ...parseLensCodes('food.coffee')]),
    );
    expect(parseLensCodes('food.meals,food.meals.ramen_noodles')).toEqual(
      parseLensCodes('food.meals'),
    );
  });
});

describe('selection labels', () => {
  it('describes short multi-part selections as "A + B"', () => {
    const d = getLensDescriptor(`${RAMEN},${PHO}`);
    expect(d.shortLabel).toBe('Ramen + Pho');
    expect(d.level).toBe('union');
    expect(d.tokens).toEqual([RAMEN, PHO]);
    expect(d.domain).toBe('food');
    expect(getLensDescriptor('food.boba,food.coffee').shortLabel).toBe(
      'Coffee + Boba & Tea',
    );
    expect(getLensDescriptor(`${RAMEN},${PHO},food.meals.thai`).shortLabel).toBe(
      'Ramen + Thai + Pho',
    );
  });

  it('collapses long selections to "N types" and keeps the full list for the tooltip', () => {
    const tokens = [103, 104, 105].map((c) => getTypeByCode(c)!.path);
    const d = getLensDescriptor(tokens.join(','));
    expect(d.shortLabel).toBe('3 types');
    expect(d.fullLabel).toBe('Diner, Breakfast & Brunch, Deli & Sandwiches');
    expect(d.nounPlural).toBe('matching places');
    const groups = getLensDescriptor(
      'food.coffee,food.boba,food.sweet,grocery.specialty',
    );
    expect(groups.shortLabel).toBe('4 categories');
    const mixed = getLensDescriptor(`${tokens[0]},${tokens[1]},food.sweet,grocery`);
    expect(mixed.shortLabel).toBe('4 selections');
  });

  it('labels mixed cross-domain selections and keeps single-token descriptors intact', () => {
    expect(getLensDescriptor(`${SUPERMARKET},${PHARMACY}`).domain).toBeNull();
    expect(getLensDescriptor('grocery,health.pharmacy').shortLabel).toBe(
      'Grocery + Pharmacies',
    );
    expect(getLensDescriptor('food.boba').shortLabel).toBe('Boba & Tea');
    expect(getLensDescriptor(RAMEN).shortLabel).toBe('Ramen');
    expect(getLensDescriptor('food').level).toBe('domain');
  });

  it('maps legacy cat modes from the compiled codes', () => {
    expect(lensToLegacyCatMode('food')).toBe('broad');
    expect(lensToLegacyCatMode('food.meals')).toBe('strict');
    expect(lensToLegacyCatMode('food.boba')).toBe('sweet');
    expect(lensToLegacyCatMode('sweet')).toBe('sweet');
    expect(lensToLegacyCatMode(`${BOBA},food.coffee`)).toBe('sweet');
    expect(lensToLegacyCatMode(`${RAMEN},${BOBA}`)).toBe('broad');
  });
});

describe('selection edits (toggle, narrow, add, remove)', () => {
  it('toggles groups additively and narrows a selected domain to the tapped group', () => {
    expect(toggleGroup('food', 'food.boba')).toBe('food.boba');
    expect(toggleGroup('food.boba', 'food.coffee')).toBe('food.coffee,food.boba');
    expect(toggleGroup('food.coffee,food.boba', 'food.boba')).toBe('food.coffee');
    // Emptying a domain falls back to the whole domain instead of nothing.
    expect(toggleGroup('food.boba', 'food.boba')).toBe('food');
  });

  it('toggles types, normalizing a type inside an already selected group away', () => {
    expect(toggleType('food', RAMEN)).toBe(RAMEN);
    expect(toggleType(RAMEN, PHO)).toBe(`${RAMEN},${PHO}`);
    expect(toggleType(`${RAMEN},${PHO}`, RAMEN)).toBe(PHO);
    // Group selected: tapping a type inside narrows the group to that type.
    expect(toggleType('food.meals', PHO)).toBe(PHO);
    // Adding a group on top of its types absorbs them.
    expect(toggleGroup(`${RAMEN},${PHO}`, 'food.meals')).toBe(
      `food.meals`,
    );
    expect(toggleType(PHO, PHO)).toBe('food');
  });

  it('exposes explicit vs implied checkbox state', () => {
    expect(getTypeSelectionState(RAMEN, RAMEN)).toBe('explicit');
    expect(getTypeSelectionState('food.meals', RAMEN)).toBe('implied');
    expect(getTypeSelectionState('food', RAMEN)).toBe('implied');
    expect(getTypeSelectionState('food.boba', RAMEN)).toBe('none');
  });

  it('distinguishes explicit, inherited, partial and unselected groups', () => {
    expect(getGroupSelectionState(getSelectionState('food.meals'), 'food.meals')).toBe('explicit');
    expect(getGroupSelectionState(getSelectionState('food'), 'food.meals')).toBe('implied');
    expect(getGroupSelectionState(getSelectionState('all'), 'food.meals')).toBe('implied');
    expect(getGroupSelectionState(getSelectionState(RAMEN), 'food.meals')).toBe('partial');
    expect(getGroupSelectionState(getSelectionState('food.boba'), 'food.meals')).toBe('none');
  });

  it('adds, replaces and removes whole domains and pills without silently dropping other items', () => {
    expect(addDomain(`${RAMEN},${PHO}`, 'grocery')).toBe(
      `${RAMEN},${PHO},grocery`,
    );
    expect(addDomain('grocery.supermarket', 'grocery')).toBe('grocery');
    expect(replaceWithDomain('health')).toBe('health');
    expect(toggleDomain('food.boba', 'food')).toBe('food');
    expect(toggleDomain('food,grocery', 'grocery')).toBe('food');
    expect(removeToken(`${RAMEN},${PHO}`, RAMEN)).toBe(PHO);
    expect(removeToken(RAMEN, RAMEN)).toBe('food');
    expect(isDefaultLens('food')).toBe(true);
    expect(isDefaultLens('food.meals')).toBe(false);
    expect([...getSelectedDomains(`${RAMEN},${PHARMACY}`)]).toEqual([
      'food',
      'health',
    ]);
  });

  it('switches directly between categories without a confirmation step', () => {
    expect(selectDomain('food', 'grocery', false)).toBe('grocery');
    expect(selectDomain('grocery', 'health', false)).toBe('health');
    expect(selectDomain(RAMEN, 'food', false)).toBe(RAMEN);
    expect(selectDomain(`${RAMEN},grocery`, 'food', false)).toBe(RAMEN);
    expect(selectDomain('all', 'health', false)).toBe('health');
  });

  it('combines categories deliberately and preserves existing narrower choices', () => {
    expect(selectDomain(RAMEN, 'grocery', true)).toBe(`${RAMEN},grocery`);
    expect(selectDomain(`${RAMEN},grocery`, 'food', true)).toBe(`${RAMEN},grocery`);
    expect(selectDomain(`${RAMEN},grocery`, 'grocery', false)).toBe('grocery');
    expect(selectDomain('all', 'food', true)).toBe('all');
  });
});

describe('URL grammar for multi-select lenses', () => {
  it('round-trips a comma-separated list with readable commas', () => {
    const parsed = parseUrlState(
      `?view=rankings&lens=${RAMEN},${PHO}`,
    );
    expect(parsed.lens).toBe(`${RAMEN},${PHO}`);
    const rebuilt = buildUrlSearch(parsed);
    expect(rebuilt).toBe(`?view=rankings&lens=${RAMEN},${PHO}`);
    expect(rebuilt).not.toContain('%2C');
    expect(parseUrlState(rebuilt)).toEqual(parsed);
  });

  it('parses percent-encoded and pipe lists identically, and normalizes order and redundancy', () => {
    const encoded = parseUrlState(`?view=compare&lens=${PHO}%2C${RAMEN}`);
    expect(encoded.lens).toBe(`${RAMEN},${PHO}`);
    const piped = parseUrlState(`?view=map&lens=${RAMEN}|${PHO}`);
    expect(piped.lens).toBe(`${RAMEN},${PHO}`);
    const redundant = parseUrlState(`?view=map&lens=food.meals,${RAMEN}`);
    expect(redundant.lens).toBe('food.meals');
    expect(buildUrlSearch(redundant)).toContain('lens=food.meals');
  });

  it('round-trips cross-domain selections across every view', () => {
    for (const view of ['map', 'rankings', 'compare'] as const) {
      const parsed = parseUrlState(
        `?view=${view}&lens=grocery.supermarket,health.pharmacy,${RAMEN}`,
      );
      expect(parsed.lens).toBe(`${RAMEN},grocery.supermarket,health.pharmacy`);
      expect(parseUrlState(buildUrlSearch(parsed))).toEqual(parsed);
    }
  });

  it('keeps shared links working: every old single lens value and legacy ?cat= / ?ccat= parameters', () => {
    expect(parseUrlState('?lens=food.boba').lens).toBe('food.boba');
    expect(parseUrlState('?lens=food.meals.ramen_noodles').lens).toBe(RAMEN);
    expect(parseUrlState('?lens=food.drinks_sweet').lens).toBe(
      'food.coffee,food.boba,food.sweet',
    );
    expect(parseUrlState('?cat=sweet').lens).toBe(
      'food.coffee,food.boba,food.sweet',
    );
    expect(parseUrlState('?cat=strict').lens).toBe('food.meals');
    expect(parseUrlState('?cat=broad').lens).toBe('food');
    expect(parseUrlState('?ccat=strict').lens).toBe('food.meals');
    expect(parseUrlState('?lens=bogus').lens).toBe('food');
    // Legacy value re-serializes to the canonical list and still parses to itself.
    const legacy = parseUrlState('?view=map&lens=food.drinks_sweet');
    expect(parseUrlState(buildUrlSearch(legacy)).lens).toBe(legacy.lens);
    // The default lens stays out of the URL.
    expect(buildUrlSearch(parseUrlState('?view=map&lens=broad'))).not.toContain(
      'lens=',
    );
  });
});

// ---------------------------------------------------------------------------
// National numbers: a selection is the exact sum of its parts
// ---------------------------------------------------------------------------

type Cell = [number, number, number, number];

/** Primary-type fixture for one campus; groups and domain totals are derived from it. */
const FIXTURE_TYPES: Record<number, Cell> = {
  101: [30, 10, 45, 40], // sit-down
  113: [10, 4, 15, 12], // ramen
  117: [6, 2, 9, 8], // pho
  140: [20, 8, 30, 25], // coffee shop
  150: [5, 2, 8, 6], // boba
  201: [15, 5, 20, 18], // supermarket
  301: [7, 3, 11, 9], // pharmacy
};

function sumCells(codes: Iterable<number>): Cell {
  const out: Cell = [0, 0, 0, 0];
  for (const c of codes) {
    const cell = FIXTURE_TYPES[c];
    if (!cell) continue;
    for (let i = 0; i < 4; i++) out[i] += cell[i];
  }
  return out;
}

const HORIZONS: MetricHorizon[] = [
  'border_10m',
  'point_10m',
  'border_15m',
  'lunch_bell',
];

function makeFixtureSite(): SiteSummary {
  const food = sumCells(getDomainById('food')!.codes);
  const grocery = sumCells(getDomainById('grocery')!.codes);
  const health = sumCells(getDomainById('health')!.codes);
  const meals = sumCells(getGroupByPath('food.meals')!.codes);
  return {
    id: 'fx',
    name: 'Fixture U',
    short_name: 'Fixture',
    city: 'Testville',
    state: 'CA',
    lat: 0,
    lon: 0,
    group: 'Top 50',
    usnews_rank: 1,
    primary_border_label: 'Border',
    primary_point_label: 'Gate',
    border_5m_broad: 0,
    border_10m_broad: food[0],
    border_10m_strict: meals[0],
    border_15m_broad: food[2],
    point_5m_broad: 0,
    point_10m_broad: food[1],
    point_10m_strict: meals[1],
    point_15m_broad: 0,
    border_crow810_broad: food[0],
    point_crow810_broad: food[1],
    border_barrier_lost: 0,
    point_barrier_lost: 0,
    indie_pct_10m: 90,
    total_pool_pois: 500,
    curve_border_broad_0_25: new Array(26).fill(food[0]),
    curve_point_broad_0_25: new Array(26).fill(food[1]),
    curve_border_strict_0_25: new Array(26).fill(meals[0]),
    curve_point_strict_0_25: new Array(26).fill(meals[1]),
    lunch_bell_broad: food[3],
    lunch_bell_strict: meals[3],
    ug_enrollment: 10000,
    domain_10m: {
      food: [food[0], food[1]],
      grocery: [grocery[0], grocery[1]],
      health: [health[0], health[1]],
    },
    domain_curves_border: {
      grocery: Object.assign(new Array(26).fill(0), {
        12: grocery[3],
        15: grocery[2],
      }),
      health: Object.assign(new Array(26).fill(0), {
        12: health[3],
        15: health[2],
      }),
    },
  };
}

function makeFixtureMetrics(
  status: TypeMetricsState['status'] = 'ready',
): NormalizedGroupMetrics {
  const site = 'fx';
  const groups: Record<string, Cell> = {};
  for (const grp of [
    'food.meals',
    'food.coffee',
    'food.boba',
    'grocery.supermarket',
    'health.pharmacy',
  ]) {
    groups[grp] = sumCells(getGroupByPath(grp)!.codes);
  }
  const groupMetrics = normalizeGroupMetricsPayload({
    schema_version: '3.1',
    counting: 'primary_type',
    groups: { [site]: groups },
  });
  const types: Record<string, Cell> = {};
  for (const [code, cell] of Object.entries(FIXTURE_TYPES)) types[code] = cell;
  const state =
    status === 'ready'
      ? normalizeTypeMetricsPayload({
          schema_version: '3.1',
          counting: 'primary_type',
          types: { [site]: types },
        })!
      : ({ status, bySite: {} } as TypeMetricsState);
  return { ...groupMetrics, typeMetrics: state };
}

describe('national lens counts are exact sums over metrics_types', () => {
  const site = makeFixtureSite();
  const gm = makeFixtureMetrics();

  it('sums a union of types at every horizon (union = sum of parts)', () => {
    for (const h of HORIZONS) {
      const idx = HORIZONS.indexOf(h);
      expect(getLensCountForSite(site, RAMEN, h, gm)).toBe(FIXTURE_TYPES[113][idx]);
      expect(getLensCountForSite(site, `${RAMEN},${PHO}`, h, gm)).toBe(
        FIXTURE_TYPES[113][idx] + FIXTURE_TYPES[117][idx],
      );
      expect(getLensCountForSite(site, `${RAMEN},${PHO},${BOBA}`, h, gm)).toBe(
        FIXTURE_TYPES[113][idx] + FIXTURE_TYPES[117][idx] + FIXTURE_TYPES[150][idx],
      );
    }
  });

  it('a group selection equals the group value and the sum of its types', () => {
    for (const h of HORIZONS) {
      const idx = HORIZONS.indexOf(h);
      const meals = getLensCountForSite(site, 'food.meals', h, gm);
      expect(meals).toBe(sumCells(getGroupByPath('food.meals')!.codes)[idx]);
      // Group chip value == listing every type of that group explicitly.
      const allMealTypes = getGroupByPath('food.meals')!.types.map((t) => t.path);
      expect(
        allMealTypes.reduce(
          (sum, path) => sum + getLensCountForSite(site, path, h, gm),
          0,
        ),
      ).toBe(meals);
    }
  });

  it('a domain equals the sum of its groups, and mixed cross-domain unions add up', () => {
    for (const h of HORIZONS) {
      const idx = HORIZONS.indexOf(h);
      const groupSum = ['food.meals', 'food.coffee', 'food.boba', 'food.sweet']
        .map((g) => getLensCountForSite(site, g, h, gm))
        .reduce((a, b) => a + b, 0);
      expect(getLensCountForSite(site, 'food', h, gm)).toBe(groupSum);
      expect(groupSum).toBe(sumCells(getDomainById('food')!.codes)[idx]);

      // Grocery + Pharmacy: a domain plus a group from another domain.
      expect(getLensCountForSite(site, 'grocery,health.pharmacy', h, gm)).toBe(
        FIXTURE_TYPES[201][idx] + FIXTURE_TYPES[301][idx],
      );
      // Mixed granularity: type + group + domain.
      expect(
        getLensCountForSite(site, `${RAMEN},food.coffee,grocery`, h, gm),
      ).toBe(
        FIXTURE_TYPES[113][idx] + FIXTURE_TYPES[140][idx] + FIXTURE_TYPES[201][idx],
      );
    }
  });

  it('redundant tokens never double count', () => {
    for (const h of HORIZONS) {
      expect(getLensCountForSite(site, `food.meals,${RAMEN}`, h, gm)).toBe(
        getLensCountForSite(site, 'food.meals', h, gm),
      );
      expect(getLensCountForSite(site, `food,${PHO},food.boba`, h, gm)).toBe(
        getLensCountForSite(site, 'food', h, gm),
      );
    }
  });

  it('reports data status honestly: type selections need metrics_types, domains and groups do not', () => {
    expect(lensNeedsTypeMetrics(`${RAMEN},${PHO}`)).toBe(true);
    expect(lensNeedsTypeMetrics('food.meals,grocery')).toBe(false);
    expect(getLensDataStatus('food.meals', makeFixtureMetrics('idle'))).toBe('ready');
    expect(getLensDataStatus(RAMEN, null)).toBe('loading');
    expect(getLensDataStatus(RAMEN, makeFixtureMetrics('idle'))).toBe('loading');
    expect(getLensDataStatus(RAMEN, makeFixtureMetrics('loading'))).toBe('loading');
    expect(getLensDataStatus(RAMEN, makeFixtureMetrics('unavailable'))).toBe(
      'unavailable',
    );
    expect(getLensDataStatus(RAMEN, gm)).toBe('ready');
  });

  it('treats missing sparse cells as 0 and never rolls a type up to its group', () => {
    expect(getLensCountForSite(site, 'food.meals.thai', 'border_10m', gm)).toBe(0);
    expect(getLensCountForSite(site, RAMEN, 'border_10m', gm)).not.toBe(
      getLensCountForSite(site, 'food.meals', 'border_10m', gm),
    );
  });

  it('keeps the v2.1 `broad - strict` fallback for legacy ?cat=sweet links without group metrics', () => {
    const legacy: SiteSummary = {
      ...site,
      domain_10m: undefined,
      group_10m: undefined,
      border_10m_broad: 496,
      border_10m_strict: 314,
    };
    expect(getLensCountForSite(legacy, 'sweet', 'border_10m')).toBe(496 - 314);
  });
});

describe('metrics_types.json parsing and lazy 404-safe loading', () => {
  it('parses the sparse schema 3.1 payload into per-site tuples', () => {
    const parsed = normalizeTypeMetricsPayload({
      schema_version: '3.1',
      counting: 'primary_type',
      types: { NYU: { '113': [1, 2, 3, 4], '117': [5, 6, 7, 8] }, empty: {} },
    });
    expect(parsed?.status).toBe('ready');
    expect(parsed?.bySite.nyu[113]).toEqual([1, 2, 3, 4]);
    expect(parsed?.bySite.empty).toEqual({});
  });

  it('rejects payloads that are not primary-type per-type files, and skips malformed cells', () => {
    expect(normalizeTypeMetricsPayload(null)).toBeNull();
    expect(normalizeTypeMetricsPayload({ types: [] })).toBeNull();
    expect(
      normalizeTypeMetricsPayload({ counting: 'any_type', types: {} }),
    ).toBeNull();
    const parsed = normalizeTypeMetricsPayload({
      counting: 'primary_type',
      types: { a: { '113': [1, 2], '117': [1, 2, 3, 4], x: [1, 2, 3, 4] } },
    });
    expect(Object.keys(parsed!.bySite.a)).toEqual(['117']);
  });

  it('resolves to `unavailable` (never throws) when the file 404s, is HTML, or the network fails', async () => {
    const realFetch = globalThis.fetch;
    try {
      __resetSiteLoaderCachesForTests();
      globalThis.fetch = (async () =>
        new Response('nope', { status: 404 })) as typeof fetch;
      expect((await fetchTypeMetrics()).status).toBe('unavailable');

      __resetSiteLoaderCachesForTests();
      globalThis.fetch = (async () =>
        new Response('<html></html>', {
          status: 200,
          headers: { 'content-type': 'text/html' },
        })) as typeof fetch;
      expect((await fetchTypeMetrics()).status).toBe('unavailable');

      __resetSiteLoaderCachesForTests();
      globalThis.fetch = (async () => {
        throw new Error('offline');
      }) as typeof fetch;
      expect((await fetchTypeMetrics()).status).toBe('unavailable');

      // Retry after a failure succeeds once the file exists.
      globalThis.fetch = (async () =>
        new Response(
          JSON.stringify({
            counting: 'primary_type',
            types: { fx: { '113': [1, 2, 3, 4] } },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )) as typeof fetch;
      expect((await fetchTypeMetrics()).status).toBe('unavailable');
      expect((await fetchTypeMetrics({ retry: true })).status).toBe('ready');
    } finally {
      globalThis.fetch = realFetch;
      __resetSiteLoaderCachesForTests();
    }
  });
});

// ---------------------------------------------------------------------------
// Explorer: primary type only
// ---------------------------------------------------------------------------

function makeExplorerSite(): RawSiteBundle {
  const poi = (id: string, t: number, t2?: number): PoiRecord => ({
    id,
    name: id,
    lat: 37.8705,
    lon: -122.2601,
    cat: t >= 140 && t <= 168 ? 'broad' : 'strict',
    t,
    ...(t2 !== undefined ? { t2 } : {}),
    src: ['osm'],
    e: 0,
    f: 0.5,
    sd: 5,
    ch: null,
  });
  return {
    id: 'mock_explorer',
    name: 'Mock',
    center: [37.8705, -122.2594],
    radius_m: 1200,
    point_presets: [
      {
        id: 'gate',
        label: 'Gate',
        description: '',
        lat: 37.87,
        lon: -122.26,
        snap: {
          edge_idx: 0,
          frac_from_u: 0,
          snap_lat: 37.87,
          snap_lon: -122.26,
          snap_dist_m: 0,
          seeds: [
            [0, 0, 0],
            [1, 111.2, 82.37],
          ],
        },
      },
    ],
    border_origins: [],
    nodes: [
      [37.87, -122.26],
      [37.871, -122.26],
    ],
    edges: [[0, 1, 112, 80, []]],
    pois: [
      poi('ramen_a', 113),
      poi('ramen_b', 113),
      poi('pho_a', 117),
      poi('boba_a', 150),
      // A CVS-style place: primary pharmacy, secondary grocery/ramen must NOT count there.
      poi('cvs', 301, 113),
      poi('market', 201),
    ],
  };
}

describe('Explorer filters by primary type only (matches national counting)', () => {
  const evalCount = (lens: string) => {
    const site = indexSiteGraph(makeExplorerSite());
    const origin = resolveOrigin(site, 'point:gate', null);
    const dj = runDijkstra(site, origin.seeds);
    return evaluatePois(site, origin, dj, {
      walkMins: 10,
      lens,
      ownershipMode: 'all',
      srcFilter: 'all',
      computeCrowFlies: false,
    }).kpi.reachableCount;
  };

  it('counts each POI under its primary type only; t2 never adds to a count', () => {
    expect(evalCount(RAMEN)).toBe(2);
    expect(evalCount(`${RAMEN},${PHO}`)).toBe(3);
    expect(evalCount(PHARMACY)).toBe(1);
    expect(evalCount(`${PHARMACY},${RAMEN}`)).toBe(3);
    expect(evalCount('health.pharmacy')).toBe(1);
  });

  it('every POI is counted exactly once across a partition of the domains', () => {
    const total =
      evalCount('food') + evalCount('grocery') + evalCount('health');
    expect(total).toBe(makeExplorerSite().pois.length);
  });

  it('poiMatchesLens ignores t2', () => {
    const cvs = makeExplorerSite().pois.find((p) => p.id === 'cvs')!;
    expect(poiMatchesLens(cvs, 'health.pharmacy')).toBe(true);
    expect(poiMatchesLens(cvs, RAMEN)).toBe(false);
    expect(poiMatchesLens(cvs, 'food')).toBe(false);
    expect(getTypeByCode(cvs.t)!.path).toBe(PHARMACY);
  });
});
