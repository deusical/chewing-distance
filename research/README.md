# Coverage research

A Research Worker Supervisor (RWS) project that completes coverage targets, such as "big tech
campuses in the Bay Area" or "the U.S. News Honor Roll hospitals". The design is in
`docs/COVERAGE_ROADMAP.md`; the code is `pipeline/chewing_distance/coverage/`.

## Targets

Targets and their records are source data, kept outside Git (`chewing-distance data pull` / `push`).

Each folder in `targets/` is one target:

- `target.json` (written by hand):
  - `title` and `definition`: the scope in words. Put scope decisions here, such as "exclude
    biotech", so every round applies them.
  - `mode`: `finite` (an authoritative list exists) or `open`.
  - `attributes`: optional facts to collect in passing, each with a short description.
  - `collection`: the collection the sites go into. Give `id` for an existing collection. For a
    new one, also give `name`, `short_name`, `description` and `display`.
- `inventory.json`: every site seen, with status `todo`, `needs_review`, `done` or `excluded`.
- `rounds.json`: the discover rounds, with the approach used and how many new sites each found.

Sites already in the collection's manifest count as `done`.

## Turns

`prepare` picks the next turn. Targets take turns: the target with work that has waited longest
goes next, so an open-ended target never blocks a finite one. For that target:

1. **Complete** up to 8 `todo` sites. The prompt lists the OSM elements and Overture buildings
   near each site, and the researcher picks the footprint parts and points from that list.
   Overture's building layer adds every large building, named or not (in US metros nearly all of
   them come from OSM), and machine-detected outlines where OSM has none. An Overture building
   goes into the manifest as a GeoJSON part. `needs_review` sites wait
   for a person, because retrying them repeats the same answer.
2. Otherwise **discover** new sites for a target. A round that finds nothing new ends
   discovery, and the target is revisited after 14 days. Excluded sites are shown with their
   reasons, and a later round may bring one back with evidence.
3. Otherwise it reports idle until the next revisit.

`finish` checks each reply against OSM:

- the elements exist;
- footprint parts are areas, near the site;
- points are near the footprint.

A reply that fails gets one correction in the same conversation. After that, sites that still
fail become `needs_review`. A site discovered without coordinates gets one more turn once its
first reply places it. Done sites are written to
`pipeline/manifests/sites_manifest_<collection>.json`, and their collection in
`collections.json` is created or updated.

## Running

For a direct coding-agent goal without RWS, see [Coverage goals](GOALS.md).
The adapter supports a target-specific prepare request using `targetId`.

The optional Research Worker Supervisor (RWS) is a separate tool, not required to run Chewing Distance. From its checkout, pass the absolute path to your own Chewing Distance research/project.json:

```powershell
npm run simple-agent -- --project '/path/to/chewing-distance/research/project.json' --once
npm run simple-agent -- --project '/path/to/chewing-distance/research/project.json'
```

Building is separate. Build a collection's done sites locally with:

```powershell
$env:PYTHONPATH = "pipeline"
python -m chewing_distance.cli update --manifest pipeline/manifests/sites_manifest_<collection>.json
```

`update` re-ingests only that manifest's sites and assembles the index from registered sites
whose bundles exist in the output directory. Before publication, verify the full previous
release and all new sites are present. Never publish a fresh worktree's partial output.
