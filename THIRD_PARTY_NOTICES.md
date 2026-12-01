# Third-party notices

See [data licensing](DATA_LICENSE.md) for scope. The original licenses remain applicable.

## Geographic sources

- **OpenStreetMap:** © OpenStreetMap contributors. [Copyright and licensing](https://www.openstreetmap.org/copyright). [ODbL 1.0](licenses/ODbL-1.0.txt). The project extracts and compresses the pedestrian network, derives site boundaries and origins, and computes accessibility metrics.
- **Overture Maps Foundation:** data from Overture and its contributors; see the [full source attributions](https://docs.overturemaps.org/attribution/), including OSM, Esri Community Maps contributors, Microsoft Global ML Building Footprints, Google Open Buildings, and other Buildings sources. Places uses source-dependent CDLA Permissive 2.0, Apache 2.0 and CC0. The configured [October 2026 release](https://docs.overturemaps.org/blog/2026/10/21/release-notes/) is documented upstream.
- **Foursquare OS Places:** Copyright 2024 Foursquare Labs, Inc. All rights reserved. Credit retained from the [Fused mirror](https://source.coop/fused/fsq-os-places/README.md) and Overture attribution. See the [publisher notice](licenses/Foursquare-NOTICE.txt) and [Apache 2.0 license](licenses/Apache-2.0.txt). Overture reports transforming Foursquare data to its schema (changed 2026-03-18). Chewing Distance further modifies source data by spatial selection, category mapping, normalization, conflation, deduplication, network snapping and JSON export. These changes are present in the dataset documented on 2026-11-30; individual site build dates may vary.
- **AllThePlaces:** data from [AllThePlaces](https://www.alltheplaces.xyz/), released under [CC0 1.0](licenses/CC0-1.0.txt) per its [repository](https://github.com/alltheplaces/alltheplaces). Locations are transformed into project-specific categories and network representations.
- **Other sources:** historical municipal business and inspection data and institutional attributes retain their original source terms. See research evidence links where available. The historical source inventory has not been exhaustively verified.

## Services and software

Esri and its contributors supply basemap tiles and imagery under [separate terms](https://www.esri.com/en-us/legal/terms/data); these tiles are not redistributed in the data files. QLever provides access to OSM data.

Third-party software dependencies retain their own licenses. See [pyproject.toml](pyproject.toml), [web/package.json](web/package.json), and the pinned [frontend lockfile](web/package-lock.json). Retain package license files and notices when redistributing third-party software or compiled bundles.
