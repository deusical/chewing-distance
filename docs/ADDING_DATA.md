# Adding a collection or refreshing data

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
