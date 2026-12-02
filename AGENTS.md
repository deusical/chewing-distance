# Chewing Distance — Repository Guide

## Engineering and release rules

- Keep main releasable: focused branches, reviewed PRs, passing CI, squash merges.
- Prefer simple, cohesive modules and existing dependencies. Separate UI, state,
  domain logic and data access. Remove replaced code; avoid speculative abstractions.
- Preserve behavior and contracts unless intentionally changing them. Test important
  regressions, not every combination. Seek independent review for substantive
  changes; inspect real browser states for UI work.
- Merging to main deploys the app to production: merge only with explicit
  authorization and never bypass gates. Private source sync and public dataset
  publication are separate; merge authorization never covers them. Follow
  [release procedures](docs/RELEASING.md).

## Development

See the [contributor guide](CONTRIBUTING.md) for a clean-checkout setup, test
commands, and the repository structure in [README.md](README.md).

- **No data in Git.** Manifests, research targets and curated bundles are ignored files at their
  usual paths. Run `chewing-distance data pull` before data work and `chewing-distance data push`
  after it; a new worktree has no data until you pull. Never force-add them.
- Ingestion, graph construction, metrics and validation: pipeline/chewing_distance/.
- The generated split release defaults to pipeline/data_out/ (ignored by Git).
- The app reads the published release at runtime. See [docs/DATA.md](docs/DATA.md).
- Worktrees can share raw caches through `CD_SHARED_PIPELINE_DIR`; see [CONTRIBUTING.md](CONTRIBUTING.md).

Run `python -m pytest tests` for code changes. Use
`chewing-distance validate --data-dir <release-dir>` for a complete generated release.

### Adding a Collection / Refreshing Data

Chewing Distance features a unified, reproducible fetch command that coordinates extraction across OpenStreetMap (QLever), Overture Maps Foundation, Foursquare OS Places, and AllThePlaces into a consistent per-site raw layout under `pipeline/cache/v3/raw/<site_id>/` (`osm.json`, `overture.json`, `fsq.json`, `atp.json`, `meta.json`).

1. **Create or update a manifest** in `pipeline/manifests/<name>.json`, and list it in a collection in `collections.json`:
   - A **collection** (`collections.json`) has an `id`, `name`, `short_name`, a `kind`, its `manifest_files`, `site_ids`, `slices`, and an optional `display` block. The web app reads titles, rank and enrollment labels, map view, filters and pills from `display`, so a new collection needs no code.
   - A site's **kind** decides how its walk origins are built (`pipeline/chewing_distance/sites.py`):
     - `site`: explicit data, for any kind of place anywhere. It's chosen automatically when a row has a `footprint`.
     - `university`, `liberal_arts`, `high_school`: the school heuristics.
   - **Explicit site row**: `id`, `name`, `short_name`, `city`, `state`, `lat`/`lon` (center), `collection`, plus:
     - `footprint`: a list of `"way/123"` / `"relation/456"` / `{"geojson": {...}}`. The border uses their union.
     - `points`: `[{label, osm | lat+lon, short_label?, main?}]`. The `main` point drives point metrics.
     - optional `anchor` (an OSM ref), `county_rels` and `attributes` (free-form, passed through to the index).

     Query scope is derived from OSM admin areas when `county_rels` is omitted, so sites outside the US work. The walk radius grows with the footprint, and `access=private` paths inside the footprint are walkable.
   - **School rows**: `id`, `name`, `short_name`, `lat`, `lon`, `county_rels`, optional `collection`.
   - `ug_enrollment` is optional. Without it a site has no per-1k rates.

2. **Fetch raw data**:
   ```bash
   # Idempotently fetch all 4 sources (skips sites with matching manifest hash & valid meta)
   PYTHONPATH=pipeline python -m chewing_distance.cli fetch --manifest pipeline/manifests/sites_manifest_all.json

   # Fetch a subset of sites or specific sources
   PYTHONPATH=pipeline python -m chewing_distance.cli fetch --manifest pipeline/manifests/sites_manifest_all.json --sites uc_berkeley,williams --sources osm,overture
   ```

3. **End-to-end update** (`fetch` -> `ingest-v3` -> `validate`):
   ```bash
   # Run full pipeline for a collection
   PYTHONPATH=pipeline python -m chewing_distance.cli update --manifest pipeline/manifests/sites_manifest_all.json

   # Maintainers only: validate the complete release and preserve all existing sites
   # before explicitly publishing. See research/GOALS.md.
   ```


### Coverage research (`research/`)

A Research Worker Supervisor project that discovers and completes sites for coverage targets
(`research/targets/<id>/target.json`) and writes done sites to their collection's manifest.
See `research/README.md` and follow `research/GOALS.md` for direct agent coverage goals.

### Frontend (`web/`)

For shared UI components, theme tokens and Storybook, see [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md). Reuse the canonical controls and review the relevant stories before changing component styles.

For browser verification, deterministic fixtures, screenshot baselines and independent UI review, follow [docs/FRONTEND_VERIFICATION.md](docs/FRONTEND_VERIFICATION.md).

```bash
cd web
npm ci
npm run dev      # Start local development server
# In a separate terminal:
npm run typecheck
npm test
npm run build    # Build production bundle into web/dist/
```

## Data Invariants

Every exported dataset must pass `chewing_distance.validate`. The published release uses split graph and POI bundles:

1. **Index Schema (`index.json`)**:
   - `schema_version in {"2.1", "3.0"}`, `walk_speed_mps == 1.35`, and `count == len(sites)`.
   - Unique site `id` values across all rows, sorted descending by `(border_10m_broad, point_10m_broad)`.
   - `ug_enrollment` is a positive integer or `None`. When it is an integer, `border_10m_per_1k == round(border_10m_broad * 1000 / ug_enrollment, 1)` and `point_10m_per_1k == round(point_10m_broad * 1000 / ug_enrollment, 1)`. When it is `None` (graduate-only schools, most non-school sites), both per-1k rates are `None`. `control` is a free string.
   - All four reachability arrays (`curve_border_broad_0_25`, `curve_point_broad_0_25`, `curve_border_strict_0_25`, `curve_point_strict_0_25`) contain exactly 26 integers (`0..25` minutes), are monotonically non-decreasing (`curve[t] <= curve[t+1]`), and satisfy `strict[t] <= broad[t]` at every minute `t`.
   - `border_barrier_lost == max(0, border_crow810_broad - border_10m_broad)` and `point_barrier_lost == max(0, point_crow810_broad - point_10m_broad)`.
   - v3 releases also publish `catalog.json` (the index without curves) and `curves/<collection>.<hash>.json`. Each site's curves are in its primary collection's file only, and catalog plus curves must equal the index row for row.

2. **Site bundles (legacy monolithic or v3 split graph and POI files)**:
   - Lossless compressed walkable graph: `nodes` holds `[lat, lon]` junction/endpoint coordinates; every edge `[u, v, dist_m, time_s, via_coords, is_steps?]` references valid 0-indexed endpoints `0 <= u, v < len(nodes)` with `u != v`, `dist_m >= 0`, `time_s >= 0`.
   - `border_origins` is non-empty, each with closed polygon `rings`, **non-empty `seeds`** (`[node_id, init_dist_m, init_time_s]`), and valid `interior_edges` / `crossing_edges` indices.
   - `point_presets` is non-empty, each snapped continuously to a valid `edge_idx` (`0 <= frac_from_u <= 1`) with reasonable `snap_dist_m` (`<= 350m`) and non-empty `seeds`.
   - `pois` have unique `id`s, `cat in {"strict", "broad"}`, valid edge snaps (`0 <= e < len(edges)`, `0 <= f <= 1`, `sd >= 0`), and unrestricted count (`not p.get("rest")`) equal to `index_row["total_pool_pois"]`.

3. **v3 split release metrics (`metrics_types.json` + `metrics_groups.json`, `schema_version == "3.1"`, `counting == "primary_type"`)**:
   - Every unrestricted POI is counted **exactly once, under its primary type `t` only** (the secondary `t2` never adds to a count, so a CVS with `t=301`, `t2=220` is a pharmacy only). Group = exact sum of its leaf types; domain = exact sum of its groups; any union of types is an exact sum.
   - Cells are `[border_10m, point_10m, border_15m, lunch]` where `lunch` is the border count within 12.5 min; a POI is counted when `border <= 15 min` or `point <= 10 min` (same time functions as `index.json`).
   - `metrics_types.json`: `{"schema_version", "counting", "types": {site_id: {"<code>": cell}}}`. **Sparse**: all-zero types are omitted. Compact (no whitespace), sorted type keys, site order identical to `metrics_groups.json` (index order), LF.
   - `metrics_groups.json`: `{"schema_version", "counting", "groups": {site_id: {group_path: cell}}}`, dense (all 17 groups per site).
   - Validator checks: type codes exist in the taxonomy and are sorted; `b10 <= lunch <= b15`; no all-zero type cells; `groups[g] == sum(types in g)` per horizon; and per domain, `sum(groups).b10 == domain_curves_border[dom][10] == domain_10m[dom][0]`, `.p10 == domain_curves_point[dom][10] == domain_10m[dom][1]`, `.b15 == domain_curves_border[dom][15]`.
   - Both files are uploaded by `r2_sync` with `SITE_CACHE_CONTROL` before `index.json` so the index only references uploaded artifacts.

## Contributions

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, validation and submission guidance.
