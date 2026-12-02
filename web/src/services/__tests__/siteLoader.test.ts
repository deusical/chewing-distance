import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  __resetSiteLoaderCachesForTests,
  assertJsonResponse,
  EMPTY_GROUP_METRICS,
  fetchCollections,
  fetchCurves,
  fetchGroupMetrics,
  fetchSiteIndex,
  fetchSiteBundle,
  getCachedSite,
  normalizeGroupMetricsPayload,
  pendingCurveCollections,
  resolveDataBaseUrl,
  resolveSiteBundleUrl,
  resolveSiteDomainPoisUrl,
  resolveSiteGraphUrl,
} from '../siteLoader';
import type {
  CollectionsManifest,
  RawDomainPoisPayload,
  RawSiteGraphBundle,
  SiteSummary,
} from '../../types/data';

const ORIGINAL_FETCH = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = ORIGINAL_FETCH;
  __resetSiteLoaderCachesForTests();
  vi.restoreAllMocks();
});

const MOCK_V3_SUMMARY: SiteSummary = {
  id: 'mock_v3',
  name: 'Mock V3 Campus',
  short_name: 'Mock V3',
  city: 'Berkeley',
  state: 'CA',
  lat: 37.872,
  lon: -122.259,
  group: 'Top 50',
  usnews_rank: 15,
  primary_border_label: 'Academic Campus Border',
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
  indie_pct_10m: 85,
  total_pool_pois: 100,
  curve_border_broad_0_25: new Array(26).fill(50),
  curve_point_broad_0_25: new Array(26).fill(25),
  curve_border_strict_0_25: new Array(26).fill(30),
  curve_point_strict_0_25: new Array(26).fill(15),
  ug_enrollment: 20000,
  control: 'Public',
  border_10m_per_1k: 2.5,
  point_10m_per_1k: 1.3,
  graph_hash: 'g1112222',
  poi_hashes: {
    food: 'f111',
    grocery: 'gr222',
  },
};

const MOCK_RAW_GRAPH: RawSiteGraphBundle = {
  id: 'mock_v3',
  name: 'Mock V3 Campus',
  center: [37.872, -122.259],
  radius_m: 1500,
  nodes: [
    [37.872, -122.259],
    [37.873, -122.259],
    [37.873, -122.258],
  ],
  edges: [
    [0, 1, 111, 82],
    [1, 2, 88, 65],
  ],
  point_presets: [
    {
      id: 'main_gate',
      label: 'Main Gate',
      description: 'Campus main gate',
      lat: 37.872,
      lon: -122.259,
      snap: {
        edge_idx: 0,
        frac_from_u: 0,
        snap_lat: 37.872,
        snap_lon: -122.259,
        snap_dist_m: 0,
        seeds: [[0, 0, 0]],
      },
    },
  ],
  border_origins: [
    {
      id: 'campus_border',
      label: 'Campus Border',
      description: 'Academic core polygon',
      rings: [
        [
          [37.871, -122.26],
          [37.873, -122.26],
          [37.873, -122.258],
          [37.871, -122.26],
        ],
      ],
      seeds: [[0, 0, 0]],
      interior_edges: [0],
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

describe('resolveDataBaseUrl & resolveSiteBundleUrl', () => {
  it('resolves published content hashes through the same-origin live development proxy', () => {
    expect(resolveSiteBundleUrl('/live-data', 'msu', { hash: 'abcd' }))
      .toBe('/live-data/sites/msu.abcd.json');
    expect(resolveSiteGraphUrl('/live-data', 'msu', 'g123'))
      .toBe('/live-data/sites/msu/graph.g123.json');
    expect(resolveSiteDomainPoisUrl('/live-data', 'msu', 'food', 'p123'))
      .toBe('/live-data/sites/msu/pois.food.p123.json');
  });
  it('falls back to /data when undefined, empty, or whitespace', () => {
    expect(resolveDataBaseUrl(undefined)).toBe('/data');
    expect(resolveDataBaseUrl('')).toBe('/data');
    expect(resolveDataBaseUrl('   ')).toBe('/data');
  });

  it('strips trailing slashes from local or remote base URLs', () => {
    expect(resolveDataBaseUrl('/data/')).toBe('/data');
    expect(resolveDataBaseUrl('https://data.chewing.dxli.dev')).toBe(
      'https://data.chewing.dxli.dev',
    );
    expect(resolveDataBaseUrl('  https://data.chewing.dxli.dev///  ')).toBe(
      'https://data.chewing.dxli.dev',
    );
  });

  it('resolves unhashed, content-hashed, and explicit bundle paths cleanly', () => {
    expect(
      resolveSiteBundleUrl('https://data.chewing.dxli.dev', 'msu', null),
    ).toBe('https://data.chewing.dxli.dev/sites/msu.json');

    expect(
      resolveSiteBundleUrl('https://data.chewing.dxli.dev/', 'msu', {
        hash: 'a1b2c3d4',
      }),
    ).toBe('https://data.chewing.dxli.dev/sites/msu.a1b2c3d4.json');

    expect(
      resolveSiteBundleUrl('/data', 'msu', {
        hash: 'a1b2c3d4',
      }),
    ).toBe('/data/sites/msu.json?v=a1b2c3d4');

    expect(
      resolveSiteBundleUrl('/data', 'msu', {
        bundle: '/sites/msu.deadbeef.json',
      }),
    ).toBe('/data/sites/msu.deadbeef.json');
  });

  it('rejects SPA text/html 200 fallback responses with a clear error', () => {
    const htmlRes = new Response('<!doctype html><html></html>', {
      status: 200,
      headers: { 'Content-Type': 'text/html; charset=utf-8' },
    });
    expect(() => assertJsonResponse(htmlRes, 'Campus bundle "foo"')).toThrow(
      /returned HTML instead of JSON/,
    );

    const jsonRes = new Response('{}', {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
    expect(() => assertJsonResponse(jsonRes, 'Campus bundle "foo"')).not.toThrow();
  });
});

describe('resolveSiteGraphUrl & resolveSiteDomainPoisUrl (v3.0 split bundles)', () => {
  it('resolves remote R2 content-hashed graph and domain POI shard URLs', () => {
    expect(
      resolveSiteGraphUrl(
        'https://data.chewing.dxli.dev',
        'uc_berkeley',
        '9f8e7d6c',
      ),
    ).toBe('https://data.chewing.dxli.dev/sites/uc_berkeley/graph.9f8e7d6c.json');

    expect(
      resolveSiteDomainPoisUrl(
        'https://data.chewing.dxli.dev',
        'uc_berkeley',
        'grocery',
        '1a2b3c4d',
      ),
    ).toBe(
      'https://data.chewing.dxli.dev/sites/uc_berkeley/pois.grocery.1a2b3c4d.json',
    );
  });

  it('resolves local dev /data query-versioned graph and domain POI shard URLs', () => {
    expect(resolveSiteGraphUrl('/data', 'uc_berkeley', '9f8e7d6c')).toBe(
      '/data/sites/uc_berkeley/graph.json?v=9f8e7d6c',
    );

    expect(
      resolveSiteDomainPoisUrl('/data', 'uc_berkeley', 'grocery', '1a2b3c4d'),
    ).toBe('/data/sites/uc_berkeley/pois.grocery.json?v=1a2b3c4d');
  });

  it('resolves unhashed fallback paths for both local dev and remote R2', () => {
    expect(resolveSiteGraphUrl('/data', 'uc_berkeley', null)).toBe(
      '/data/sites/uc_berkeley/graph.json',
    );
    expect(
      resolveSiteGraphUrl('https://data.chewing.dxli.dev', 'uc_berkeley', ''),
    ).toBe('https://data.chewing.dxli.dev/sites/uc_berkeley/graph.json');

    expect(
      resolveSiteDomainPoisUrl('/data', 'uc_berkeley', 'grocery', undefined),
    ).toBe('/data/sites/uc_berkeley/pois.grocery.json');
    expect(
      resolveSiteDomainPoisUrl(
        'https://data.chewing.dxli.dev',
        'uc_berkeley',
        'grocery',
        '   ',
      ),
    ).toBe('https://data.chewing.dxli.dev/sites/uc_berkeley/pois.grocery.json');
  });
});

describe('fetchSiteBundle legacy monolithic coverage', () => {
  it('validates each lens on shared and cached loads, preserving explicitly covered zero', async () => {
    const summary = { ...MOCK_V3_SUMMARY, graph_hash: undefined, poi_hashes: undefined };
    const fetchMock = vi.fn(async () => jsonResponse({ ...MOCK_RAW_GRAPH, pois: [] }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const food = fetchSiteBundle('mock_v3', 'food', { summary });
    const grocery = fetchSiteBundle('mock_v3', 'grocery', { summary });
    await expect(grocery).rejects.toThrow('Destination data unavailable');
    const loaded = await food;
    expect(loaded.pois).toEqual([]);
    expect(loaded.loadedDomains?.has('food')).toBe(true);
    await expect(fetchSiteBundle('mock_v3', 'food,grocery', { summary })).rejects.toThrow('grocery');
    await expect(fetchSiteBundle('mock_v3', 'grocery', { summary })).rejects.toThrow('grocery');
    const zeroSummary = { ...summary, domain_curves_border: { grocery: new Array(26).fill(0) } };
    const zero = await fetchSiteBundle('mock_v3', 'food,grocery', { summary: zeroSummary });
    expect(zero.loadedDomains?.has('grocery')).toBe(true);
    expect(zero.pois).toEqual([]);
    const inconsistentSummary = { ...summary, domain_curves_border: { grocery: new Array(26).fill(1) } };
    await expect(fetchSiteBundle('mock_v3', 'grocery', { summary: inconsistentSummary })).rejects.toThrow('grocery');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('rejects a missing POI list rather than inventing a covered food zero', async () => {
    globalThis.fetch = vi.fn(async () => jsonResponse(MOCK_RAW_GRAPH)) as unknown as typeof fetch;
    const summary = { ...MOCK_V3_SUMMARY, graph_hash: undefined, poi_hashes: undefined };
    await expect(fetchSiteBundle('mock_v3', 'food', { summary })).rejects.toThrow('Invalid destination data');
    expect(getCachedSite('mock_v3')).toBeUndefined();
  });
});

describe('fetchSiteBundle v3.0 Split-Bundle Lazy Loader', () => {
  it('lazily fetches only required domain shards and preserves CSR graph TypedArrays across lens switches', async () => {
    const foodPayload: RawDomainPoisPayload = {
      domain: 'food',
      pois: [
        {
          id: 'food_boba_1',
          name: 'Boba Guys',
          lat: 37.8725,
          lon: -122.259,
          cat: 'broad',
          t: 150,
          src: ['osm', 'overture'],
          e: 0,
          f: 0.4,
          sd: 4,
        },
        {
          id: 'food_coffee_1',
          name: 'Blue Bottle Coffee',
          lat: 37.8728,
          lon: -122.259,
          cat: 'broad',
          t: 141,
          src: ['osm'],
          e: 0,
          f: 0.7,
          sd: 5,
        },
      ],
    };

    const groceryPayload: RawDomainPoisPayload = {
      domain: 'grocery',
      pois: [
        {
          id: 'grocery_sm_1',
          name: "Trader Joe's",
          lat: 37.873,
          lon: -122.2584,
          cat: 'broad',
          t: 201,
          src: ['osm', 'foursquare'],
          e: 1,
          f: 0.5,
          sd: 6,
        },
      ],
    };

    const requestedUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requestedUrls.push(url);
      if (
        url ===
        'https://data.chewing.dxli.dev/sites/mock_v3/graph.g1112222.json'
      ) {
        return jsonResponse(MOCK_RAW_GRAPH);
      }
      if (
        url ===
        'https://data.chewing.dxli.dev/sites/mock_v3/pois.food.f111.json'
      ) {
        return jsonResponse(foodPayload);
      }
      if (
        url ===
        'https://data.chewing.dxli.dev/sites/mock_v3/pois.grocery.gr222.json'
      ) {
        return jsonResponse(groceryPayload);
      }
      return new Response('Not Found', { status: 404 });
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    // 1. Initial call with `food.boba`: fetches ONLY `graph.g1112222.json` + `pois.food.f111.json`
    const res1 = await fetchSiteBundle('mock_v3', 'food.boba', {
      summary: MOCK_V3_SUMMARY,
      baseUrl: 'https://data.chewing.dxli.dev',
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(requestedUrls).toEqual([
      'https://data.chewing.dxli.dev/sites/mock_v3/graph.g1112222.json',
      'https://data.chewing.dxli.dev/sites/mock_v3/pois.food.f111.json',
    ]);
    expect(res1.isSplitBundle).toBe(true);
    expect(res1.loadedDomains?.has('food')).toBe(true);
    expect(res1.loadedDomains?.has('grocery')).toBe(false);
    expect(res1.pois.map((p) => p.id)).toEqual(['food_boba_1', 'food_coffee_1']);

    // 2. Switch lens to `grocery.supermarket`: fetches ONLY `pois.grocery.gr222.json` (1 call)
    const res2 = await fetchSiteBundle('mock_v3', 'grocery.supermarket', {
      summary: MOCK_V3_SUMMARY,
      baseUrl: 'https://data.chewing.dxli.dev',
    });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(requestedUrls[2]).toBe(
      'https://data.chewing.dxli.dev/sites/mock_v3/pois.grocery.gr222.json',
    );
    expect(res2.adjHead).toBe(res1.adjHead);
    expect(res2.adjTo).toBe(res1.adjTo);
    expect(res2.pois).not.toBe(res1.pois);
    expect(res2.loadedDomains?.has('food')).toBe(true);
    expect(res2.loadedDomains?.has('grocery')).toBe(true);
    expect(res2.pois.map((p) => p.id)).toEqual([
      'food_boba_1',
      'food_coffee_1',
      'grocery_sm_1',
    ]);
    expect(getCachedSite('mock_v3')).toBe(res2);

    // 3. Switch lens back to `food.coffee`: 0 network calls!
    const res3 = await fetchSiteBundle('mock_v3', 'food.coffee', {
      summary: MOCK_V3_SUMMARY,
      baseUrl: 'https://data.chewing.dxli.dev',
    });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(res3.adjHead).toBe(res1.adjHead);
    expect(res3.pois).toBe(res2.pois);

    // 4. Unpublished domain is unavailable, not a covered zero.
    await expect(fetchSiteBundle('mock_v3', 'transit.rail', {
      summary: MOCK_V3_SUMMARY,
      baseUrl: 'https://data.chewing.dxli.dev',
    })).rejects.toThrow('Destination data unavailable');
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(getCachedSite('mock_v3')?.loadedDomains?.has('transit')).toBe(false);

    // Published v3 indexes omit nonfood shards when their POI pool is empty.
    const zeroSummary: SiteSummary = { ...MOCK_V3_SUMMARY, domain_10m: { transit: [0, 0] } };
    const zero = await fetchSiteBundle('mock_v3', 'transit.rail', { summary: zeroSummary });
    expect(zero.loadedDomains?.has('transit')).toBe(true);
    expect(zero.pois).toEqual(res3.pois);
    const mixed = await fetchSiteBundle('mock_v3', 'food,transit,grocery', { summary: zeroSummary });
    expect(mixed.pois).toEqual(res3.pois);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('loads a fresh omitted-zero domain without requesting a nonexistent shard', async () => {
    const summary: SiteSummary = { ...MOCK_V3_SUMMARY, domain_10m: { transit: [0, 0] } };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes('/graph.') ? jsonResponse(MOCK_RAW_GRAPH) : new Response('Not found', { status: 404 }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const loaded = await fetchSiteBundle('mock_v3', 'transit', { summary });
    expect(loaded.pois).toEqual([]);
    expect(loaded.loadedDomains?.has('transit')).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await expect(fetchSiteBundle('mock_v3', 'health', { summary })).rejects.toThrow('Destination data unavailable');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not cache failed shards as empty; a retry can load a genuine empty shard', async () => {
    let response = () => new Response('Not found', { status: 404 });
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes('/graph.') ? jsonResponse(MOCK_RAW_GRAPH) : response()) as unknown as typeof fetch;
    // An advertised shard must still load successfully even at a zero-count horizon.
    const summary: SiteSummary = { ...MOCK_V3_SUMMARY, domain_10m: { food: [0, 0] } };
    const load = () => fetchSiteBundle('mock_v3', 'food', { summary });
    await expect(load()).rejects.toThrow('404');
    expect(getCachedSite('mock_v3')?.loadedDomains?.has('food')).toBe(false);
    response = () => new Response('<html></html>', { headers: { 'Content-Type': 'text/html' } });
    await expect(load()).rejects.toThrow('HTML');
    response = () => jsonResponse({ domain: 'food' });
    await expect(load()).rejects.toThrow('Invalid destination data');
    response = () => jsonResponse({ domain: 'grocery', pois: [] });
    await expect(load()).rejects.toThrow('Invalid destination data');
    response = () => jsonResponse({ domain: 'food', pois: [] });
    const loaded = await load();
    expect(loaded.loadedDomains?.has('food')).toBe(true);
    expect(loaded.pois).toEqual([]);
  });
});

describe('fetchCollections, fetchGroupMetrics & normalizeGroupMetricsPayload', () => {
  it('does not cache invalid indexes or failed requests, but caches successful retries', async () => {
    const valid = { schema_version: '3.0', count: 1, walk_speed_mps: 1.35, curves: {}, sites: [MOCK_V3_SUMMARY] };
    const fetch = vi.fn()
      .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
      .mockResolvedValueOnce(jsonResponse({ ...valid, sites: {} }))
      .mockResolvedValueOnce(jsonResponse({ ...valid, sites: [null] }))
      .mockResolvedValueOnce(jsonResponse(valid));
    globalThis.fetch = fetch;
    await expect(fetchSiteIndex()).rejects.toThrow('503');
    await expect(fetchSiteIndex()).rejects.toThrow('valid catalog');
    await expect(fetchSiteIndex()).rejects.toThrow('valid catalog');
    expect(await fetchSiteIndex()).toEqual(valid);
    expect(await fetchSiteIndex()).toEqual(valid);
    expect(fetch).toHaveBeenCalledTimes(4);
  });

  it('retries failed group metrics without clearing successfully loaded data', async () => {
    const raw = { groups: { mock_v3: { 'food.coffee': [2, 1, 3, 2] } } };
    const fetch = vi.fn()
      .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
      .mockResolvedValueOnce(jsonResponse({}))
      .mockResolvedValueOnce(jsonResponse(raw));
    globalThis.fetch = fetch;
    expect(await fetchGroupMetrics()).toBe(EMPTY_GROUP_METRICS);
    expect(await fetchGroupMetrics()).toBe(EMPTY_GROUP_METRICS);
    const recovered = await fetchGroupMetrics();
    expect(recovered.bySite.mock_v3['food.coffee']).toMatchObject({ border_10m: 2, point_10m: 1 });
    expect(await fetchGroupMetrics()).toBe(recovered);
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it('parses the site-major `build-v3` metrics_groups.json shape and the group-major shape', () => {
    // Exact shape written by pipeline `build_v3_split_release`.
    const siteMajor = normalizeGroupMetricsPayload({
      schema_version: '3.0',
      groups: {
        barnard: { 'food.boba': [36, 32], 'grocery.supermarket': [12, 7] },
        columbia: { 'food.boba': [70, 28] },
      },
    });
    expect(siteMajor.bySite.barnard['food.boba']).toMatchObject({ border_10m: 36, point_10m: 32 });
    expect(siteMajor.bySite.barnard['grocery.supermarket'].border_10m).toBe(12);
    expect(siteMajor.bySite.columbia['food.boba'].border_10m).toBe(70);
    expect(siteMajor.populatedGroups.has('food.boba')).toBe(true);

    const groupMajor = normalizeGroupMetricsPayload({
      groups: { 'food.boba': { barnard: 36 } },
    });
    expect(groupMajor.bySite.barnard['food.boba'].border_10m).toBe(36);
  });

  it('rejects collections on 404, SPA text/html, or network error, and accepts valid JSON', async () => {
    const url = 'https://data.chewing.dxli.dev';
    const mock = (f: () => Promise<Response>) => {
      __resetSiteLoaderCachesForTests();
      globalThis.fetch = vi.fn(f) as unknown as typeof fetch;
    };
    mock(async () => new Response('Not Found', { status: 404 }));
    await expect(fetchCollections(url)).rejects.toThrow('404');

    mock(async () => new Response('<!doctype html>', {
      status: 200,
      headers: { 'Content-Type': 'text/html; charset=utf-8' },
    }));
    await expect(fetchCollections(url)).rejects.toThrow('HTML');

    mock(async () => {
      throw new Error('Network offline');
    });
    await expect(fetchCollections(url)).rejects.toThrow('Network offline');

    mock(async () => jsonResponse({ collections: [null] }));
    await expect(fetchCollections(url)).rejects.toThrow('valid manifest');

    mock(async () => jsonResponse({ schema_version: '1.0', collections: [] }));
    await expect(fetchCollections(url)).rejects.toThrow('valid manifest');

    const manifest: CollectionsManifest = { schema_version: '3.0-custom', collections: [{
      id: 'fixture', name: 'Fixture collection', short_name: 'Fixture', description: '',
      default_metric: 'border_10m_broad', denominator: 'none', count: 1, site_ids: ['mock_v3'], slices: [],
    }] };
    mock(async () => jsonResponse(manifest));
    expect(await fetchCollections(url)).toEqual(manifest);
    const { slices, ...withoutSlices } = manifest.collections[0];
    mock(async () => jsonResponse({ ...manifest, collections: [withoutSlices] }));
    expect(await fetchCollections(url)).toEqual(manifest);
  });

  it('treats missing group metrics as unavailable, never as invented values', async () => {
    const url = 'https://data.chewing.dxli.dev';
    expect(EMPTY_GROUP_METRICS.populatedGroups.size).toBe(0);
    globalThis.fetch = vi.fn(
      async () => new Response('Not Found', { status: 404 }),
    ) as unknown as typeof fetch;
    expect(await fetchGroupMetrics(url)).toBe(EMPTY_GROUP_METRICS);

    __resetSiteLoaderCachesForTests();
    globalThis.fetch = vi.fn(async () =>
      jsonResponse({ sites: { uc_berkeley: { 'grocery.supermarket': [14, 6, 21, 16] } } }),
    ) as unknown as typeof fetch;
    const remote = await fetchGroupMetrics(url);
    expect(remote.fromRemote).toBe(true);
    expect([...remote.populatedGroups]).toEqual(['grocery.supermarket']);
    expect(remote.bySite.uc_berkeley['grocery.supermarket']).toEqual({
      border_10m: 14,
      point_10m: 6,
      border_15m: 21,
      lunch_bell: 16,
    });
  });

  it('normalizes multi-shape group metric payloads and dynamically overrides base records', () => {
    const base = normalizeGroupMetricsPayload(
      {
        uc_berkeley: {
          'food.boba': [32, 18, 40, 35],
          'food.coffee': [65, 31, 80, 70],
        },
      },
      undefined,
      false,
    );
    expect(base.fromRemote).toBe(false);
    expect(base.bySite.uc_berkeley['food.boba'].border_10m).toBe(32);
    expect(base.bySite.uc_berkeley['food.coffee'].point_10m).toBe(31);

    const overridden = normalizeGroupMetricsPayload(
      {
        schema_version: '3.0',
        sites: [
          {
            id: 'UC_Berkeley',
            groups: {
              'food.boba': {
                border_10m: 44,
                point_10m: 22,
                border_15m: 52,
                lunch_bell: 48,
                indie_pct_10m: 91,
              },
            },
          },
        ],
        groups: {
          'transit.rail': {
            uc_berkeley: 3,
          },
        },
      },
      base,
      true,
    );

    expect(overridden.fromRemote).toBe(true);
    // Overridden group takes new remote values
    expect(overridden.bySite.uc_berkeley['food.boba']).toEqual({
      border_10m: 44,
      point_10m: 22,
      border_15m: 52,
      lunch_bell: 48,
      indie_pct_10m: 91,
      curve_border_0_25: undefined,
      curve_point_0_25: undefined,
    });
    // Untouched base group remains intact
    expect(overridden.bySite.uc_berkeley['food.coffee']).toEqual({
      border_10m: 65,
      point_10m: 31,
      border_15m: 80,
      lunch_bell: 70,
    });
    // Newly added group is indexed in both `bySite` and `populatedGroups`
    expect(overridden.bySite.uc_berkeley['transit.rail']).toEqual({
      border_10m: 3,
    });
    expect(overridden.populatedGroups.has('transit.rail')).toBe(true);
    // Base object was not mutated
    expect(base.bySite.uc_berkeley['food.boba'].border_10m).toBe(32);
  });
});

describe('catalog and per-collection curves', () => {
  const curve = Array.from({ length: 26 }, (_, minute) => minute);
  const row = (id: string, collection: string): SiteSummary => {
    const site: Partial<SiteSummary> = { ...MOCK_V3_SUMMARY, id, collection };
    delete site.curve_border_broad_0_25;
    delete site.curve_point_broad_0_25;
    delete site.curve_border_strict_0_25;
    delete site.curve_point_strict_0_25;
    delete site.domain_curves_border;
    delete site.domain_curves_point;
    return site as SiteSummary;
  };
  const catalog = {
    schema_version: '3.0', count: 3, walk_speed_mps: 1.35,
    curves: { universities: 'aaaa1111', hospitals: 'bbbb2222' },
    sites: [row('u1', 'universities'), row('h1', 'hospitals'), row('u2', 'universities')],
  };
  const part = (collection: string, ids: string[]) => ({
    schema_version: '3.0', collection,
    sites: Object.fromEntries(ids.map(id => [id, { curve_border_broad_0_25: curve, domain_curves_border: { food: curve } }])),
  });

  it('falls back to the full index only when the catalog is not published', async () => {
    const full = { schema_version: '3.0', count: 1, walk_speed_mps: 1.35, sites: [MOCK_V3_SUMMARY] };
    const fetch = vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith('/catalog.json') ? new Response('Not found', { status: 404 }) : jsonResponse(full));
    globalThis.fetch = fetch as unknown as typeof globalThis.fetch;
    expect(await fetchSiteIndex()).toEqual(full);
    expect(pendingCurveCollections()).toEqual([]);
    expect(fetch.mock.calls.map(([url]) => String(url).split('/').pop())).toEqual(['catalog.json', 'index.json']);
  });

  it('loads curves for the requested places once and merges them into the index', async () => {
    const fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/catalog.json')) return jsonResponse(catalog);
      if (url.endsWith('/curves/universities.aaaa1111.json')) return jsonResponse(part('universities', ['u1', 'u2']));
      if (url.endsWith('/curves/hospitals.bbbb2222.json')) return jsonResponse(part('hospitals', ['h1']));
      return new Response('Not found', { status: 404 });
    });
    globalThis.fetch = fetch as unknown as typeof globalThis.fetch;
    const index = await fetchSiteIndex();
    expect(index.sites[0].curve_border_broad_0_25).toBeUndefined();
    expect(pendingCurveCollections(['u2'])).toEqual(['universities']);

    const [first, second] = await Promise.all([fetchCurves(['universities']), fetchCurves(['universities'])]);
    expect(second).toBe(first);
    expect(first.sites.find(s => s.id === 'u2')?.curve_border_broad_0_25).toEqual(curve);
    expect(first.sites.find(s => s.id === 'u2')?.name).toBe(MOCK_V3_SUMMARY.name);
    expect(first.sites.find(s => s.id === 'h1')?.curve_border_broad_0_25).toBeUndefined();
    expect(pendingCurveCollections()).toEqual(['hospitals']);

    const all = await fetchCurves(pendingCurveCollections());
    expect(all.sites.every(s => s.domain_curves_border?.food?.length === 26)).toBe(true);
    expect(pendingCurveCollections()).toEqual([]);
    await fetchCurves(['universities', 'hospitals']);
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it('rejects invalid curve files and retries them later', async () => {
    let body: unknown = part('hospitals', ['h1']);
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith('/catalog.json') ? jsonResponse(catalog) : jsonResponse(body)) as unknown as typeof globalThis.fetch;
    await fetchSiteIndex();
    await expect(fetchCurves(['universities'])).rejects.toThrow('invalid');
    expect(pendingCurveCollections()).toContain('universities');
    body = part('universities', ['u1', 'u2']);
    const index = await fetchCurves(['universities']);
    expect(index.sites.find(s => s.id === 'u1')?.curve_border_broad_0_25).toEqual(curve);
  });
});
