import { describe, expect, it } from 'vitest';
import {
  ALL_TAXONOMY_GROUPS,
  ALL_TAXONOMY_TYPES,
  getGroupByPath,
  inferV2PoiTypeCode,
  parseLensCodes,
  poiMatchesLens,
  TAXONOMY_DOMAINS,
} from '../taxonomy';
import {
  filterCollectionOptions,
  getCollectionOrder,
  matchesCollection,
  matchesSlice,
} from '../collections';
import rawCollections from '../../testing/collections.fixture.json';
import type {
  CollectionsManifest,
  PoiCategory,
  PoiRecord,
  SiteSummary,
} from '../../types/data';

function makePoi(
  name: string,
  cat: PoiCategory,
  extra?: Partial<PoiRecord>,
): PoiRecord {
  return {
    id: `poi_${name.toLowerCase().replace(/[^a-z0-9]+/g, '_')}`,
    name,
    lat: 37.872,
    lon: -122.259,
    cat,
    src: ['osm'],
    e: 0,
    f: 0.5,
    sd: 5,
    ...extra,
  };
}

function makeSite(
  id: string,
  overrides?: Partial<SiteSummary>,
): SiteSummary {
  return {
    id,
    name: id,
    short_name: id,
    city: 'Test City',
    state: 'CA',
    lat: 37.872,
    lon: -122.259,
    group: 'Top 50',
    usnews_rank: 20,
    primary_border_label: 'Campus Border',
    primary_point_label: 'Main Gate',
    border_5m_broad: 20,
    border_10m_broad: 50,
    border_10m_strict: 30,
    border_15m_broad: 75,
    point_5m_broad: 10,
    point_10m_broad: 25,
    point_10m_strict: 15,
    point_15m_broad: 40,
    border_crow810_broad: 55,
    point_crow810_broad: 30,
    border_barrier_lost: 5,
    point_barrier_lost: 5,
    indie_pct_10m: 80,
    total_pool_pois: 100,
    curve_border_broad_0_25: new Array(26).fill(50),
    curve_point_broad_0_25: new Array(26).fill(25),
    curve_border_strict_0_25: new Array(26).fill(30),
    curve_point_strict_0_25: new Array(26).fill(15),
    ug_enrollment: 15000,
    control: 'Public',
    border_10m_per_1k: 3.3,
    point_10m_per_1k: 1.7,
    ...overrides,
  };
}

const FIXTURE = rawCollections as unknown as CollectionsManifest;

describe('canonical 3-level taxonomy structure & lens compiler', () => {
  it('contains all 7 canonical domains and 17 canonical groups with disjoint code ranges', () => {
    expect(TAXONOMY_DOMAINS.map((d) => d.domain)).toEqual([
      'food',
      'grocery',
      'health',
      'transit',
      'third_places',
      'fitness',
      'essentials',
    ]);
    expect(TAXONOMY_DOMAINS).toHaveLength(7);
    expect(ALL_TAXONOMY_GROUPS).toHaveLength(17);

    expect(ALL_TAXONOMY_GROUPS.map((g) => g.path)).toEqual([
      'food.meals',
      'food.coffee',
      'food.boba',
      'food.sweet',
      'grocery.supermarket',
      'grocery.specialty',
      'grocery.convenience',
      'health.pharmacy',
      'health.care',
      'transit.rail',
      'transit.bus',
      'transit.micromobility',
      'third_places.study_culture',
      'third_places.outdoors',
      'third_places.entertainment',
      'fitness.gym',
      'essentials.daily',
    ]);

    for (const dom of TAXONOMY_DOMAINS) {
      const [lo, hi] = dom.codeRange;
      expect(dom.codes.size).toBeGreaterThan(0);
      for (const code of dom.codes) {
        expect(code).toBeGreaterThanOrEqual(lo);
        expect(code).toBeLessThanOrEqual(hi);
      }
    }
    expect(ALL_TAXONOMY_TYPES.length).toBeGreaterThan(50);
  });

  it('compiles parseLensCodes & evaluates poiMatchesLens across domains, groups, leaf types and unions on the primary type only', () => {
    const foodCodes = parseLensCodes('food');
    const bobaCodes = parseLensCodes('food.boba');
    const coffeeCodes = parseLensCodes('food.coffee');
    const sweetCodes = parseLensCodes('food.sweet');
    const ramenCodes = parseLensCodes('food.meals.ramen_noodles');
    const supermarketCodes = parseLensCodes('grocery.supermarket');
    const pharmacyCodes = parseLensCodes('health.pharmacy');
    const railCodes = parseLensCodes('transit.rail');

    expect([...bobaCodes]).toEqual([150, 151]);
    expect([...coffeeCodes]).toEqual([140, 141, 142]);
    expect([...ramenCodes]).toEqual([113]);
    expect([...sweetCodes].every((c) => c >= 160 && c <= 168)).toBe(true);
    expect([...supermarketCodes].every((c) => c >= 200 && c <= 299)).toBe(true);
    expect([...pharmacyCodes].every((c) => c >= 300 && c <= 399)).toBe(true);
    expect([...railCodes].every((c) => c >= 400 && c <= 499)).toBe(true);

    for (const c of [...bobaCodes, ...coffeeCodes, ...sweetCodes, ...ramenCodes]) {
      expect(foodCodes.has(c)).toBe(true);
    }

    // Comma and pipe union queries produce identical sets
    const commaUnion = parseLensCodes('food.boba,food.coffee');
    const pipeUnion = parseLensCodes('food.boba|food.coffee');
    const expectedUnion = new Set([...bobaCodes, ...coffeeCodes]);
    expect(commaUnion).toEqual(expectedUnion);
    expect(pipeUnion).toEqual(expectedUnion);
    expect(() => parseLensCodes('unknown.domain')).toThrow();

    // Primary `t` matching across domains/groups/types/unions
    const ramenPoi = makePoi('Marugame Udon', 'strict', { t: 113 });
    const bobaPoi = makePoi('Boba Guys', 'broad', { t: 150 });
    const coffeePoi = makePoi('Blue Bottle Coffee', 'broad', { t: 141 });
    const sweetPoi = makePoi('Tartine Bakery', 'broad', { t: 160 });
    const smCode = [...getGroupByPath('grocery.supermarket')!.codes][0];
    const rxCode = [...getGroupByPath('health.pharmacy')!.codes][0];
    const railCode = [...getGroupByPath('transit.rail')!.codes][0];

    const supermarketWithPharmacy = makePoi('Safeway & Pharmacy', 'broad', {
      t: smCode,
      t2: rxCode,
    });
    const railStation = makePoi('Downtown Berkeley BART', 'broad', {
      t: railCode,
    });

    expect(poiMatchesLens(ramenPoi, 'food')).toBe(true);
    expect(poiMatchesLens(ramenPoi, 'food.meals.ramen_noodles')).toBe(true);
    expect(poiMatchesLens(ramenPoi, 'food.boba')).toBe(false);

    expect(poiMatchesLens(bobaPoi, 'food.boba')).toBe(true);
    expect(poiMatchesLens(bobaPoi, 'food.coffee')).toBe(false);
    expect(poiMatchesLens(bobaPoi, 'food.boba,food.coffee')).toBe(true);
    expect(poiMatchesLens(coffeePoi, 'food.boba|food.coffee')).toBe(true);
    expect(poiMatchesLens(sweetPoi, 'food.sweet')).toBe(true);
    expect(poiMatchesLens(sweetPoi, 'food.boba,food.coffee')).toBe(false);

    // Secondary `t2` never matches: a POI is counted under its primary type only
    expect(poiMatchesLens(supermarketWithPharmacy, 'grocery.supermarket')).toBe(
      true,
    );
    expect(poiMatchesLens(supermarketWithPharmacy, 'health.pharmacy')).toBe(
      false,
    );
    expect(poiMatchesLens(supermarketWithPharmacy, 'transit.rail')).toBe(false);
    expect(poiMatchesLens(railStation, 'transit.rail')).toBe(true);
  });

  it('maps v2 broad & strict food POIs into strictly disjoint leaf code ranges via inferV2PoiTypeCode', () => {
    // Boba / tea (`150..151`)
    const bobaGuys = inferV2PoiTypeCode(makePoi('Boba Guys', 'broad'));
    const sharetea = inferV2PoiTypeCode(makePoi('Sharetea', 'broad'));
    const bubbleTeaCuisine = inferV2PoiTypeCode(
      makePoi('Sweetheart Cafe', 'broad', { cuisine: 'bubble_tea' }),
    );
    const teaHouse = inferV2PoiTypeCode(makePoi('Asha Matcha Tea House', 'broad'));
    for (const code of [bobaGuys, sharetea, bubbleTeaCuisine, teaHouse]) {
      expect(code).toBeGreaterThanOrEqual(150);
      expect(code).toBeLessThanOrEqual(151);
    }

    // Coffee / cafes (`140..142`)
    const peets = inferV2PoiTypeCode(makePoi("Peet's Coffee", 'broad'));
    const blueBottle = inferV2PoiTypeCode(makePoi('Blue Bottle', 'broad'));
    const genericCafe = inferV2PoiTypeCode(makePoi('Strada Corner Cafe', 'broad'));
    for (const code of [peets, blueBottle, genericCafe]) {
      expect(code).toBeGreaterThanOrEqual(140);
      expect(code).toBeLessThanOrEqual(142);
    }

    // Bakeries & sweets (`160..168`)
    const tartine = inferV2PoiTypeCode(makePoi('Tartine Bakery', 'broad'));
    const saltStraw = inferV2PoiTypeCode(makePoi('Salt & Straw', 'broad'));
    const krispyKreme = inferV2PoiTypeCode(makePoi('Krispy Kreme', 'broad'));
    for (const code of [tartine, saltStraw, krispyKreme]) {
      expect(code).toBeGreaterThanOrEqual(160);
      expect(code).toBeLessThanOrEqual(168);
    }

    // Strict meal cuisines (`101..130`), strictly disjoint from `140..168`
    expect(inferV2PoiTypeCode(makePoi('Marugame Udon', 'strict'))).toBe(113);
    expect(inferV2PoiTypeCode(makePoi('La Taqueria', 'strict'))).toBe(109);
    expect(inferV2PoiTypeCode(makePoi('Cheese Board Pizza', 'strict'))).toBe(106);

    const strictSamples = [
      makePoi('Marugame Udon', 'strict'),
      makePoi('La Taqueria', 'strict'),
      makePoi('Cheese Board Pizza', 'strict'),
      makePoi('Corner Coffee Kitchen', 'strict'),
      makePoi('Crossroads Dining Commons', 'strict', { dining: true }),
      makePoi('Neighborhood Bistro', 'strict'),
    ];
    for (const p of strictSamples) {
      const code = inferV2PoiTypeCode(p);
      expect(code).toBeGreaterThanOrEqual(101);
      expect(code).toBeLessThanOrEqual(130);
      expect(code < 140 || code > 168).toBe(true);
    }
  });
});

describe('multi-collection & slice membership (matchesCollection & matchesSlice)', () => {
  it('supports a growing manifest and searches collections by names, aliases and keywords', () => {
    const additions = Array.from({ length: 50 }, (_, i) => ({
      ...FIXTURE.collections[0], id: `new_collection_${i}`, name: `Research Collection ${i}`,
      short_name: `Research ${i}`, site_ids: [`new_site_${i}`], slices: [],
    }));
    const manifest: CollectionsManifest = { ...FIXTURE, collections: [...FIXTURE.collections, ...additions] };
    expect(getCollectionOrder(manifest)).toHaveLength(FIXTURE.collections.length + 50);
    const options = additions.map((def) => ({ id: def.id, title: def.name, count: 1, keywords: `${def.short_name} hospital` }));
    expect(filterCollectionOptions(options, '')).toHaveLength(50);
    expect(filterCollectionOptions(options, 'hospital 49').map((o) => o.id)).toEqual(['new_collection_49']);
    expect(filterCollectionOptions(options, 'NEW COLLECTION 49').map((o) => o.id)).toEqual(['new_collection_49']);
    expect(filterCollectionOptions(options, 'nonexistent')).toEqual([]);
    expect(matchesCollection(makeSite('new_site_49'), 'new_collection_49', manifest)).toBe(true);
    expect(matchesCollection(makeSite('new_site_49'), 'new_collection_48', manifest)).toBe(false);
  });
  it('matches National Universities slices (big_ten, ivy_league, uc_system)', () => {
    for (const id of ['umich', 'ucla', 'osu']) {
      const site = makeSite(id);
      expect(matchesCollection(site, 'universities', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'big_ten', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'ivy_league', FIXTURE)).toBe(false);
    }

    for (const id of ['harvard', 'columbia', 'princeton']) {
      const site = makeSite(id, { control: 'Private' });
      expect(matchesCollection(site, 'universities', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'ivy_league', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'big_ten', FIXTURE)).toBe(false);
    }

    for (const id of ['uc_berkeley', 'ucsd']) {
      const site = makeSite(id, { group: 'UC / Top 50' });
      expect(matchesCollection(site, 'universities', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'uc_system', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'universities', 'uc', FIXTURE)).toBe(true);
    }
  });

  it('matches Liberal Arts slices (nescac, claremont_5cs)', () => {
    for (const id of ['williams', 'amherst']) {
      const site = makeSite(id, { control: 'Private', group: 'Top 50 LAC' });
      expect(matchesCollection(site, 'liberal_arts', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'liberal_arts', 'nescac', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'liberal_arts', 'claremont_5cs', FIXTURE)).toBe(false);
    }

    for (const id of ['pomona', 'harvey_mudd']) {
      const site = makeSite(id, { control: 'Private', group: 'Top 50 LAC' });
      expect(matchesCollection(site, 'liberal_arts', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'liberal_arts', 'claremont_5cs', FIXTURE)).toBe(true);
      expect(matchesSlice(site, 'liberal_arts', 'nescac', FIXTURE)).toBe(false);
    }
  });

  it('matches Bay Area High Schools regional and district slices (mills_hs & lowell_hs)', () => {
    const millsHs = makeSite('mills_hs', {
      control: 'High School',
      group: 'High School',
    });
    expect(matchesCollection(millsHs, 'hs_bay_area', FIXTURE)).toBe(true);
    expect(matchesSlice(millsHs, 'hs_bay_area', 'peninsula', FIXTURE)).toBe(true);
    expect(matchesSlice(millsHs, 'hs_bay_area', 'smuhsd', FIXTURE)).toBe(true);
    expect(matchesSlice(millsHs, 'hs_bay_area', 'district_smuhsd', FIXTURE)).toBe(true);
    expect(matchesSlice(millsHs, 'hs_bay_area', 'sf', FIXTURE)).toBe(false);

    const lowellHs = makeSite('lowell_hs', {
      control: 'High School',
      group: 'High School',
    });
    expect(matchesCollection(lowellHs, 'hs_bay_area', FIXTURE)).toBe(true);
    expect(matchesSlice(lowellHs, 'hs_bay_area', 'sf', FIXTURE)).toBe(true);
    expect(matchesSlice(lowellHs, 'hs_bay_area', 'san_francisco', FIXTURE)).toBe(true);
    expect(matchesSlice(lowellHs, 'hs_bay_area', 'sfusd', FIXTURE)).toBe(true);
    expect(matchesSlice(lowellHs, 'hs_bay_area', 'district_sfusd', FIXTURE)).toBe(true);
    expect(matchesSlice(lowellHs, 'hs_bay_area', 'peninsula', FIXTURE)).toBe(false);
  });

  it('resolves legacy 4-slug aliases bidirectionally across collections and conference slices (valparaiso <-> drake, utk_chatt <-> wvu)', () => {
    const valparaiso = makeSite('valparaiso', { control: 'Private' });
    const drake = makeSite('drake', { control: 'Private' });
    const utkChatt = makeSite('utk_chatt', { control: 'Public' });
    const wvu = makeSite('wvu', { control: 'Public' });

    expect(matchesCollection(valparaiso, 'universities', FIXTURE)).toBe(true);
    expect(matchesCollection(drake, 'universities', FIXTURE)).toBe(true);
    expect(matchesCollection(utkChatt, 'universities', FIXTURE)).toBe(true);
    expect(matchesCollection(wvu, 'universities', FIXTURE)).toBe(true);

    // WVU is in Big 12, so both canonical `wvu` and legacy `utk_chatt` match `big_12`
    expect(matchesSlice(wvu, 'universities', 'big_12', FIXTURE)).toBe(true);
    expect(matchesSlice(utkChatt, 'universities', 'big_12', FIXTURE)).toBe(true);

    // Bidirectional slice expansion: a slice listing `drake` matches `valparaiso` and vice versa
    const customManifest: CollectionsManifest = {
      schema_version: '3.0',
      collections: [
        {
          ...FIXTURE.collections[0],
          slices: [
            {
              id: 'mvc_canonical',
              label: 'MVC Canonical',
              kind: 'conference',
              count: 1,
              site_ids: ['drake'],
            },
            {
              id: 'mvc_legacy',
              label: 'MVC Legacy',
              kind: 'conference',
              count: 1,
              site_ids: ['valparaiso'],
            },
          ],
        },
      ],
    };
    expect(
      matchesSlice(valparaiso, 'universities', 'mvc_canonical', customManifest),
    ).toBe(true);
    expect(
      matchesSlice(drake, 'universities', 'mvc_legacy', customManifest),
    ).toBe(true);
  });
});
