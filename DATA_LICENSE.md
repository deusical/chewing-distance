# Data licensing and provenance

The [MIT license](LICENSE) covers original project software and documentation. It does not relicense third-party data, maps, logos, or derived geographic databases. The [published dataset](https://data.chewing.dxli.dev/index.json) is publicly downloadable. It is subject to source and derivative-database terms. No datasets are stored in this repository.

| Source | Applicable terms | Role |
| --- | --- | --- |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) | [ODbL 1.0](licenses/ODbL-1.0.txt) | Walking graph, site geometry, POIs |
| [Overture Places](https://docs.overturemaps.org/attribution/#places) | Source-dependent [CDLA Permissive 2.0](licenses/CDLA-Permissive-2.0.txt), [Apache 2.0](licenses/Apache-2.0.txt), [CC0 1.0](licenses/CC0-1.0.txt) | POIs |
| [Overture Buildings](https://docs.overturemaps.org/attribution/#buildings) | [ODbL 1.0](licenses/ODbL-1.0.txt), with underlying source attributions | Footprint candidates |
| [Foursquare OS Places](https://opensource.foursquare.com/os-places/) | [Apache 2.0](licenses/Apache-2.0.txt), [publisher notice](licenses/Foursquare-NOTICE.txt) | POIs, including via Fused and Overture |
| [AllThePlaces](https://www.alltheplaces.xyz/) | [CC0 1.0](licenses/CC0-1.0.txt) | Chain locations |
| Municipal records (historical, where used) | Source-specific | Business and health inspection records |
| Site attributes and evidence | Source-specific | Institutional information, employment, enrollment, and source links |

The OSM-derived walking graph and OSM-derived site geometry are distributed under ODbL 1.0. To the extent that conflated POIs and other geographic data constitute derivative databases under ODbL, the project's contributions to those derivative databases are offered under ODbL 1.0. Preserve applicable source licenses and notices when redistributing. Independently licensed source material retains its source terms. No blanket MIT or CC0 grant over all data is asserted.

The pipeline conflates records rather than preserving every source as an independent layer. Overture Places became a multi-license dataset in September 2025; a record's license depends on its original source. See the [OSMF licensing FAQ](https://osmfoundation.org/wiki/Licence_and_Legal_FAQ), [Overture attribution](https://docs.overturemaps.org/attribution/) and [September 2025 release notes](https://docs.overturemaps.org/blog/2025/09/24/release-notes/). See also [third-party notices](THIRD_PARTY_NOTICES.md).

## Release provenance and outstanding verification

At this documentation revision the pipeline defaults are Overture 2026-10-21.0, Foursquare 2025-01-10 and AllThePlaces 2026-10-31-13-32-34. These are configuration defaults, not proof that every published site used these snapshots. Actual inputs are recorded in the raw cache metadata. OSM is queried from a live service.

Before describing the entire data release as cleared for unrestricted redistribution, verify:

- Actual source releases and source-specific licenses, including Overture provenance through conflation.
- Municipal, rankings and other third-party records in historical releases.
- Full notices and license texts accompanying the downloadable R2 data, not only in this repository.
- ODbL access to the applicable derivative databases or alteration files and the scope and provenance of downloadable artifacts.

These review items do not add restrictions to rights already granted by upstream licenses.

Geographic data: © OpenStreetMap contributors; Overture Maps Foundation and its contributors; Foursquare Labs, Inc.; AllThePlaces; other credited sources as applicable. Map tiles and imagery have separate provider terms.
