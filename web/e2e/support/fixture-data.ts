import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { SiteSummary, RawSiteBundle, RawSiteGraphBundle, PoiRecord, CollectionsManifest } from '../../src/types/data';

const WALK_MPS = 1.35;

/** A synthetic street grid as a v2 monolithic bundle (the loader still supports that format). */
function gridSite(id: string, name: string, lat0: number, lon0: number, spacing: number) {
  const n = 25, mid = (n - 1) / 2, half = 3;
  const dLat = spacing / 111_195, dLon = dLat / Math.cos(lat0 * Math.PI / 180);
  const at = (r: number, c: number): [number, number] => [lat0 + (r - mid) * dLat, lon0 + (c - mid) * dLon];
  const node = (r: number, c: number) => r * n + c;
  const nodes = Array.from({ length: n * n }, (_, i) => at(Math.floor(i / n), i % n));
  const edges: RawSiteBundle['edges'] = [];
  const pois: PoiRecord[] = [];
  const seconds: { border: number; point: number; strict: boolean }[] = [];
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) for (const [r2, c2] of [[r, c + 1], [r + 1, c]]) {
    if (r2 >= n || c2 >= n) continue;
    const e = edges.length;
    edges.push([node(r, c), node(r2, c2), spacing, spacing / WALK_MPS, []]);
    if ((r * 7 + c * 3 + (r2 > r ? 5 : 0)) % 11) continue;
    const [la, lo] = at(r, c), strict = (r + c) % 3 !== 0;
    pois.push({ id: `${id}_${e}`, name: `Fixture Place ${e}`, lat: la, lon: lo, cat: strict ? 'strict' : 'broad',
      tag: strict ? 'amenity=restaurant' : 'amenity=cafe', src: ['osm'], e, f: 0, sd: 0 });
    const dr = Math.abs(r - mid), dc = Math.abs(c - mid), t = spacing / WALK_MPS;
    seconds.push({ border: (Math.max(0, dr - half) + Math.max(0, dc - half)) * t, point: (dr + dc) * t, strict });
  }
  const ring = [at(mid - half, mid - half), at(mid - half, mid + half), at(mid + half, mid + half),
    at(mid + half, mid - half), at(mid - half, mid - half)];
  const seeds: [number, number, number][] = [];
  for (let k = -half; k <= half; k++) for (const [r, c] of [[mid - half, mid + k], [mid + half, mid + k], [mid + k, mid - half], [mid + k, mid + half]])
    seeds.push([node(r, c), 0, 0]);
  const bundle: RawSiteBundle = {
    id, name, short_name: name, city: 'Test City', state: 'CA', center: [lat0, lon0], default_zoom: 15, radius_m: 2000,
    nodes, edges, pois,
    point_presets: [{ id: 'main', label: 'Main point', description: 'Synthetic test origin', lat: lat0, lon: lon0,
      snap: { edge_idx: edges.findIndex(x => x[0] === node(mid, mid)), frac_from_u: 0, snap_lat: lat0, snap_lon: lon0,
        snap_dist_m: 0, seeds: [[node(mid, mid), 0, 0]] } }],
    border_origins: [{ id: 'boundary', label: 'Boundary', description: 'Synthetic test perimeter', mode: 'open_perimeter',
      rings: [ring], seeds, interior_edges: [], crossing_edges: [], gates: [] }],
  };
  const curve = (key: 'border' | 'point', strictOnly: boolean) => Array.from({ length: 26 }, (_, m) =>
    seconds.filter(s => s[key] <= m * 60 && (!strictOnly || s.strict)).length);
  const bb = curve('border', false), pb = curve('point', false), bs = curve('border', true), ps = curve('point', true);
  const summary: SiteSummary = {
    id, name, short_name: name, city: 'Test City', state: 'CA', lat: lat0, lon: lon0, group: 'Fixture',
    collection: 'universities', usnews_rank: null, control: 'Public', ug_enrollment: 20000,
    primary_border_label: 'Boundary', primary_point_label: 'Main point', valid_until_min: 25,
    border_5m_broad: bb[5], border_10m_broad: bb[10], border_10m_strict: bs[10], border_15m_broad: bb[15],
    point_5m_broad: pb[5], point_10m_broad: pb[10], point_10m_strict: ps[10], point_15m_broad: pb[15],
    border_crow810_broad: bb[10], point_crow810_broad: pb[10], border_barrier_lost: 0, point_barrier_lost: 0,
    indie_pct_10m: 100, total_pool_pois: pois.length,
    border_10m_per_1k: bb[10] / 20, point_10m_per_1k: pb[10] / 20,
    curve_border_broad_0_25: bb, curve_point_broad_0_25: pb, curve_border_strict_0_25: bs, curve_point_strict_0_25: ps,
  };
  return { bundle, summary };
}

// Everything served to browser tests is synthetic.
export function fixtureData(root: string) {
  const read = (path: string) => JSON.parse(readFileSync(resolve(root, path), 'utf-8'));
  const sites: SiteSummary[] = [];
  const files = new Map<string, string>();
  const put = (name: string, value: unknown) => {
    const body = JSON.stringify(value);
    files.set(name, body);
    return createHash('sha256').update(body).digest('hex');
  };
  const grids = [
    gridSite('fixture_north', 'Fixture North', 37.87, -122.26, 100),
    gridSite('fixture_south', 'Fixture South', 37.37, -121.9, 140),
  ];
  for (const { bundle, summary } of grids) {
    put('sites/' + bundle.id + '.json', bundle);
    sites.push(summary);
  }

  const arrivals: Record<string, unknown> = {};
  const typeMetrics: Record<string, unknown> = {};
  const scenarios = [
    { id: 'fixture_positive', name: 'Fixture Positive', collection: 'universities', count: 2, covered: true },
    { id: 'fixture_zero', name: 'Fixture Zero', collection: 'universities', count: 0, covered: true },
    { id: 'fixture_missing', name: 'Fixture Missing', collection: 'universities', count: 0, covered: false },
    { id: 'fixture_tech', name: 'Fixture Technology', collection: 'tech_campuses', count: 1, covered: true },
  ];
  for (const [i, s] of scenarios.entries()) {
    const lat = 37.42 + i * 0.02, lon = -122.1 + i * 0.02;
    const graph: RawSiteGraphBundle = {
      id: s.id, name: s.name, short_name: s.name, city: 'Test City', state: 'CA',
      collection: s.collection, center: [lat,lon], default_zoom: 16, radius_m: 1000,
      nodes: [[lat,lon],[lat,lon+0.0009]], edges: [[0,1,81,60,[]]],
      point_presets: [{id:'main',label:'Main point',description:'Synthetic test origin',lat,lon,
        snap:{edge_idx:0,frac_from_u:0,snap_lat:lat,snap_lon:lon,snap_dist_m:0,seeds:[[0,0,0],[1,81,60]]}}],
      border_origins: [{id:'boundary',label:'Boundary',description:'Synthetic test perimeter',mode:'open_perimeter',
        rings:[[[lat-0.0001,lon-0.0001],[lat+0.0001,lon-0.0001],[lat+0.0001,lon],[lat-0.0001,lon],[lat-0.0001,lon-0.0001]]],
        seeds:[[0,0,0]],interior_edges:[],crossing_edges:[],gates:[[lat,lon]]}],
    };
    const graph_hash = put('sites/'+s.id+'/graph.json', graph);
    const pois: PoiRecord[] = Array.from({length:s.count}, (_,j) => ({
      id:s.id+'_'+j, name:'Fixture Restaurant '+(j+1), lat, lon:lon+0.0009*(j+1)/2,
      cat:'strict', t:101, src:['fixture'], e:0, f:(j+1)/2, sd:0,
    }));
    const poi_hashes: Record<string,string> = {};
    // An explicitly covered but empty food shard is a known zero, not missing.
    if (s.covered) poi_hashes.food = put('sites/'+s.id+'/pois.food.json', {domain:'food',pois});
    else poi_hashes.grocery = put('sites/'+s.id+'/pois.grocery.json', {domain:'grocery',pois:[]});
    const bins = pois.map((p) => [Math.ceil(p.f*2),1]);
    arrivals[s.id] = {graph_hash,poi_hashes,types:s.count?{'101':[bins,bins]}:{}};
    if (s.covered) typeMetrics[s.id] = s.count ? {'101':[s.count,s.count,s.count,s.count]} : {};
    const curve = Array.from({length:26},(_,minute) => minute === 0 ? 0 : s.count);
    const summary = {
      id:s.id,name:s.name,short_name:s.name,city:'Test City',state:'CA',lat,lon,group:'Fixture',
      collection:s.collection,usnews_rank:null,primary_border_label:'Boundary',primary_point_label:'Main point',
      graph_hash,poi_hashes,valid_until_min:25,
      border_5m_broad:s.count,border_10m_broad:s.count,border_10m_strict:s.count,border_15m_broad:s.count,
      point_5m_broad:s.count,point_10m_broad:s.count,point_10m_strict:s.count,point_15m_broad:s.count,
      border_crow810_broad:s.count,point_crow810_broad:s.count,border_barrier_lost:0,point_barrier_lost:0,
      indie_pct_10m:0,total_pool_pois:s.count,
      curve_border_broad_0_25:curve,curve_point_broad_0_25:curve,
      curve_border_strict_0_25:curve,curve_point_strict_0_25:curve,
      ...(s.covered ? {domain_10m:{food:s.count},domain_point_10m:{food:s.count},
        domain_15m:{food:s.count},domain_curves_border:{food:curve},domain_curves_point:{food:curve}} : {}),
    } satisfies SiteSummary;
    sites.push(summary);
  }
  put('index.json',{schema_version:'3.0',count:sites.length,walk_speed_mps:WALK_MPS,sites});
  // Like the publisher: the catalog omits curves, which live in one file per primary collection.
  const curveFields = ['curve_border_broad_0_25','curve_point_broad_0_25','curve_border_strict_0_25',
    'curve_point_strict_0_25','domain_curves_border','domain_curves_point'] as const;
  const partitions: Record<string, Record<string, Partial<SiteSummary>>> = {};
  const catalogSites = sites.map(site => {
    const row: Record<string, unknown> = {...site};
    const curves: Partial<SiteSummary> = {};
    for (const field of curveFields) {
      if (field in row) Object.assign(curves, {[field]: row[field]});
      delete row[field];
    }
    (partitions[String(site.collection)] ??= {})[site.id] = curves;
    return row;
  });
  const curveHashes: Record<string,string> = {};
  for (const [collection, part] of Object.entries(partitions)) {
    const body = {schema_version:'3.0',collection,sites:part};
    const digest = createHash('sha256').update(JSON.stringify(body)).digest('hex').slice(0, 8);
    put(`curves/${collection}.${digest}.json`, body);
    curveHashes[collection] = digest;
  }
  put('catalog.json',{schema_version:'3.0',count:sites.length,walk_speed_mps:WALK_MPS,curves:curveHashes,sites:catalogSites});
  const manifest = read('src/testing/collections.fixture.json') as CollectionsManifest;
  for (const c of manifest.collections) {
    c.site_ids = [
      ...(c.id === 'universities' ? grids.map(g => g.summary.id) : []),
      ...scenarios.filter(s => s.collection === c.id).map(s => s.id),
    ];
    c.count = c.site_ids.length;
    c.slices = [];
  }
  put('collections.json',manifest);
  put('metrics_arrivals.json',{schema_version:'1.0',counting:'primary_type',bin_seconds:30,max_seconds:1500,sites:arrivals});
  put('metrics_types.json',{schema_version:'1.0',counting:'primary_type',types:typeMetrics});
  return files;
}
