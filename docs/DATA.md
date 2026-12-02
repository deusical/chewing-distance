# Published data

Chewing Distance publishes JSON at [data.chewing.dxli.dev](https://data.chewing.dxli.dev/index.json), backed by Cloudflare R2. Reading requires no account or API token. See [licensing](../DATA_LICENSE.md) and [attribution](../THIRD_PARTY_NOTICES.md).

The live index contained 623 sites on November 30, 2026. It is a rolling release; read the index for the current count.

| Path relative to data base URL | Contents |
| --- | --- |
| `index.json` | Site metadata, metrics, curves, graph and POI content hashes |
| `catalog.json` | `index.json` without curves, plus a hash for each collection's curve file |
| `curves/{collection}.{hash}.json` | Curves for the sites whose primary `collection` is that collection |
| `collections.json` | Collection membership and display configuration |
| `metrics_types.json` | Sparse primary-type reachability counts |
| `metrics_groups.json` | Sparse taxonomy-group reachability counts |
| `metrics_arrivals.json` | Optional 30-second primary-type arrival histograms |
| `sites/{id}/graph.{graph_hash}.json` | Walking graph, boundaries and presets |
| `sites/{id}/pois.{domain}.{poi_hash}.json` | POIs for one domain with graph snaps |
| `sites/{id}.{hash}.json` | Older monolithic bundle, where available |

Start with a fresh index and use the hashes from that exact index. Keep the index and referenced URLs together to reproduce results. Do not assume an unhashed site URL exists. The optional `metrics_arrivals.json` sidecar (see [METRIC_ENGINE.md](METRIC_ENGINE.md)) is only usable where its hashes match the release.

`catalog.json` is the smaller entry point for loading. Each site's curves are in
exactly one curve file, the one for its primary `collection`; merging a catalog
row with its curves gives that site's `index.json` row. `index.json` remains
complete.

In split releases, the publisher omits empty non-food POI shards and records
`domain_10m[domain] = [0, 0]`. An omitted hash with that explicit zero pair
represents a published empty destination pool; an omitted hash without the pair
is unavailable. An advertised shard must load successfully even if its 10-minute
counts are zero. These rules do not extend the site's walking coverage limit.

## Download example

```python
import json
from urllib.request import urlopen

base = "https://data.chewing.dxli.dev"

def get(path):
    with urlopen(f"{base}/{path}", timeout=30) as response:
        return json.load(response)

index = get("index.json")
print(index["schema_version"], index["count"])
site = next(row for row in index["sites"] if row["id"] == "uc_berkeley")
if site.get("graph_hash"):
    graph = get(f"sites/{site['id']}/graph.{site['graph_hash']}.json")
    digest = site.get("poi_hashes", {}).get("food")
    if digest:
        food = get(f"sites/{site['id']}/pois.food.{digest}.json")
else:
    bundle = get(f"sites/{site['id']}.{site['hash']}.json")
```

Use bounded concurrency, caching and retries for bulk downloads. This rolling service has no uptime or retention guarantee.

## Interpretation

The seven POI domains are food, grocery, health, transit, third places, fitness and essentials. Each POI contributes once through its primary taxonomy type ([taxonomy](../web/src/data/taxonomy.json)). The graph uses estimated speeds (1.35 m/s on ordinary paths and 0.85 m/s on stairs) and preserves distances and times during compression. Boundary results model access from mapped site boundaries and gates; point results start at a landmark. Coverage and counts depend on source quality, access tags, boundaries, and POI matching. Missing data is not zero. Destinations not reached within the evaluated horizon are not assigned fabricated times. This is not a guarantee of travel time, route safety, accessibility or business availability.

See [repository guide](../AGENTS.md) for data invariants and [metric engine](METRIC_ENGINE.md) for measurements and resolution.
