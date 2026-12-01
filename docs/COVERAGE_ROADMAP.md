# Coverage architecture and roadmap

The coverage system expands Chewing Distance to new kinds of places without changing the frontend. It separates source-backed site research from geographic data fetching, analysis and publication.

## Implemented

- Generic site definitions: one or more OSM/GeoJSON footprint parts, named origins, optional anchor and sourced attributes. School-specific heuristics remain supported.
- Data-driven collections: manifests and display settings determine collection membership, ranking labels, slices and map presentation.
- Research targets: a definition, finite/open mode, inventory of candidates with explicit statuses, and a discovery log.
- Research adapter: selects a bounded completion or discovery task, supplies OSM and Overture candidates, verifies submitted geometry and origins, records review cases, and merges verified sites into manifests.
- Local data updates: fetch, ingest and validate a chosen manifest while preserving previously built, registered sites in the output index.

See [research workflow](../research/README.md) and [coverage goals](../research/GOALS.md) for the current protocol, commands and publication safeguards.

## Continuing work

Expand coverage using defensible target definitions and concrete evidence. Keep optional denominators unknown unless supported. An open-ended inventory reaching saturation is not proof of exhaustive coverage. Improve review tooling and reproducibility where real research runs identify gaps.

Keep source acquisition, site verification and dataset publication separate. Do not publish an incomplete release or claim a site is built merely because its manifest entry is verified.
