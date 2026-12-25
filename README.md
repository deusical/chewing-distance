# Chewing Distance

[Explore the live application](https://chewing.dxli.dev/) · [Download the data](docs/DATA.md) · [Data licenses](DATA_LICENSE.md)

Chewing Distance measures what you can reach on foot from real places. It uses a pedestrian street network rather than straight-line circles, and measures accessibility from mapped site boundaries and named point origins.

The public dataset contained **623 sites on November 30, 2026**, across national universities, liberal arts colleges, Bay Area high schools, Bay Area tech campuses and Honor Roll hospitals. Collections are data-driven, and new types of places can be added without changing the analytical interface. The live count is available in the [published index](https://data.chewing.dxli.dev/index.json).

## Application

- **Explorer**: inspect the walking network, reachable POIs, site boundaries and landmark origins; change the time budget and origin interactively.
- **Rankings**: compare collections by accessible counts, time to a target, additional destinations across time windows and boundary-to-point ratios. Filter by requirements, add metric columns, inspect the leaderboard, map and scatter plot, and export CSV.
- **Compare**: compare up to four places in maps or accessibility curves with shared controls.
- Seven POI domains: food, grocery, health, transit, third places, fitness and essentials. Select groups or individual taxonomy types.

## Method

The Python pipeline builds each site from explicit or school-specific boundaries and point presets. It extracts walkable ways from OpenStreetMap, assigns modeled walking speeds, compresses degree-2 chains while retaining their geometry, distance and travel time, and continuously snaps origins and destinations to graph edges.

Boundary routing uses mapped gates or a porous perimeter as appropriate; school heuristics also clip oversized land-grant parcels to their academic core. The graph uses modeled speeds of 1.35 m/s on ordinary paths and 0.85 m/s on stairs.

The current unified fetcher uses OpenStreetMap, Overture Maps, Foursquare Open Source Places and AllThePlaces. Normalization, spatial matching, address and identity evidence, category compatibility and former-tenant filtering are used to combine POIs. Historical data may also include municipal records. Source completeness, staleness, access tags, deduplication and site definitions affect the results.

Every unrestricted POI contributes exactly once through its primary taxonomy type. The pipeline computes shortest-path reachability curves and summary counts; the browser also routes directly on the compressed graph. Time-to-target metrics use the first matching indexed interval (30-second arrival bins where available, or supported one-minute legacy curves); they do not interpolate or fabricate arrival times. A covered zero differs from unavailable or censored data.

See the [data guide](docs/DATA.md), [metric engine](docs/METRIC_ENGINE.md) and [data invariants](docs/DATA_INVARIANTS.md) for the schema, invariants and calculation details.

## Run locally

Use Python 3.10+ (CI uses 3.12) and Node.js 22.12+ on the Node 22 LTS line.

```bash
# From repository root
python -m pip install --upgrade pip
python -m pip install -e .
python -m pytest tests -v

cd web
npm ci
npm run dev        # Uses the published dataset through a local proxy
```

In another terminal, run frontend checks and the component catalog. See [CONTRIBUTING.md](CONTRIBUTING.md) for full setup instructions:

```bash
cd web
npm run typecheck
npm test
npm run build
npm run storybook
```

See [design system](docs/DESIGN_SYSTEM.md) for shared UI components and design tokens. No Cloudflare credentials are needed to develop the frontend or download public data.

## Repository structure

| Path | Purpose |
| --- | --- |
| `pipeline/chewing_distance/` | Data fetch, site construction, network compression, POI conflation, ingestion, validation and CLI |
| `pipeline/manifests/taxonomy.json` | POI taxonomy |
| `research/` | Coverage research workflow |
| `web/` | React, TypeScript, Vite, Leaflet, Base UI and Storybook |
| `tests/` | Pipeline tests on synthetic fixtures |
| `docs/` | Data, metric engine, design and engineering documentation |

## Where the data lives

This repository holds code only. Datasets change often, are large, and carry their own licenses, so they are versioned separately:

- **Published release**: public at `data.chewing.dxli.dev` (Cloudflare R2). The app reads it at runtime.
- **Source data** (site manifests, research inventories, curated origins): private, versioned R2 snapshots. Maintainers use `chewing-distance data pull` and `chewing-distance data push`.
- **Raw caches and local builds**: ignored by Git.

## Build and extend the data

Define sites and collections in `pipeline/manifests/` (local, ignored by Git). Explicit sites have a footprint (OSM references or GeoJSON), named point origins, and optional attributes with provenance. See [coverage research](research/README.md) and [research goals](research/GOALS.md) for adding and verifying sites.

```bash
# Fetch a small subset to develop or test
chewing-distance fetch --manifest pipeline/manifests/sites_manifest_all.json --sites uc_berkeley --sources osm,overture

# Full local fetch, ingest and validation for a manifest
chewing-distance update --manifest pipeline/manifests/sites_manifest_all.json
```

Raw source caches and generated releases are ignored by Git. The production dataset is hosted separately on Cloudflare R2 using content-hashed graph and POI files. Use the [download guide](docs/DATA.md) to obtain data directly without building it. Publishing is a separate, credentialed action; it is not required for local development.

## Contributing and licenses

Bug reports and improvements to data coverage, provenance, routing, analysis and usability are welcome. For site corrections, include a source URL, the affected site ID, and OSM element references or other concrete evidence when available. Run the relevant checks before submitting changes; see [CONTRIBUTING.md](CONTRIBUTING.md). Report security issues privately as described in [SECURITY.md](SECURITY.md).

Original software is licensed under [MIT](LICENSE). Geographic data is subject to [separate data licenses](DATA_LICENSE.md); see [third-party notices](THIRD_PARTY_NOTICES.md) for attribution. The application and data are provided as-is; modeled routes are not a guarantee of actual travel time, access or safety.
