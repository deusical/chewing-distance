# Data invariants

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
