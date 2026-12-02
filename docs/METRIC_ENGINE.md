# Generalized accessibility metrics

Rankings now uses a common typed measurement query for its table, map, scatter,
summary, independent requirements and custom columns. Legacy measurement IDs and
shared URLs continue to work. The primary picker supports integer minutes 1–25
(plus the legacy lunch bell where applicable); detailed analytical queries
support half-minute steps from 0–25.

Measures:

- Reachable count at a specified origin and time.
- Nearest / time to N places (first indexed interval reaching the target).
- Additional places between two times at the same origin.
- Boundary-to-main-point count ratio (undefined for a zero denominator).

Counts at indexed interval endpoints are exact. Times are rounded **up** to the
first matching indexed interval, not interpolated; the arrival sidecar provides
30-second resolution, and older domain curves provide one-minute resolution.
Respect each site's validity horizon. A covered zero is a numeric zero;
unavailable data is not zero, and a target not reached is a censored result
with the evaluated horizon, not a fabricated arrival time.

Requirements are independent AND conditions (a definite failure decides the
result even with another unknown condition). Up to six requirements and six
custom columns are supported, with definitions in the shared URL. CSV exports
current filtered/sorted rows, primary/custom query results and requirement
results, including units, status and time resolution; it is not a dump of
every legacy table field.

## Arrival sidecar

For a v3 split release already present on disk:

```powershell
$env:PYTHONPATH = 'pipeline'
python -m chewing_distance.cli build-arrivals --data-dir <split-release-dir>
```

An optional `--sites id1,id2` limits generation to a pilot. Output is
`metrics_arrivals.json` beside the existing index. The builder verifies shard
hashes and parity with existing metric counts and domain curves; validation
also checks a sidecar when present. No publishing is performed.
Subsequent split-release builds into a directory containing the sidecar refresh
it for the entire new index, so an ordinary data update cannot leave stale arrivals.

Schema 1.0 stores `bin_seconds: 30`, `max_seconds: 1500`, and
`counting: "primary_type"`. Each site has its graph and POI shard hashes and a
dictionary of primary taxonomy codes. Each code contains two sparse histograms
(boundary, then main point) of `[bin,count]` pairs. Bin zero is exact zero;
bin k covers ((k-1)*30,k*30] seconds. Restricted destinations are excluded.
Missing codes in a covered domain mean zero. Omitted split-release domains with
an explicit `domain_10m` pair `[0, 0]` are published empty pools (see [DATA.md](DATA.md));
other missing domains/sites are unavailable.
The browser only uses a site row whose hashes match the current release.

## Local preview with published read-only data

```powershell
cd web
$env:CD_LOCAL_ARRIVAL_INDEX = '<absolute-path-to-metrics_arrivals.json>'
npm run dev -- --host 127.0.0.1 --port 5182
```

The optional dev-only middleware serves the local sidecar and proxies other
requests to the existing published release. No production URL or publication
workflow is changed. If the sidecar is missing or stale, supported legacy
measurements remain available and unsupported queries report unavailable.
A production release with arrival metrics must contain a complete validated sidecar
for its matching index. The publisher includes the file in its release digest and
rollback metadata; subsequent releases must regenerate it. See [release procedures](RELEASING.md).

Existing Explorer and Compare live routing are preserved; Rankings transfers
the selected site's origin and time budget to Explorer when exploring a result.
