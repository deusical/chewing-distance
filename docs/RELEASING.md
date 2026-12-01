# Releases

Merging code, promoting the application, syncing private source snapshots and
publishing public data are distinct actions. Production requires explicit
maintainer authorization.

## Merge gate

Use a focused PR; verify branch protection requires the Release checks job (Python, secret scan, frontend
typecheck/unit tests/build/Storybook and browser checks). For app changes, inspect
the local application against the published live data before merging; use the
same-origin live-data development proxy. Resolve findings; squash-merge and delete the branch.
Seek independent review for substantive changes without imposing a second
human approval on a solo-maintained repository.

## Application

Keep Cloudflare Workers Builds as the sole build/promotion mechanism. Set the
production deploy command to `npx wrangler versions upload`, not
`wrangler deploy`; verify the setting before merging. The main-branch trigger
creates release candidates, not live deployments. Automatic PR previews are not
required; do not widen public-data CORS or add build triggers for this gate.

1. Check successful CI and Cloudflare build for the approved main commit. Match
   the build commit to the candidate Worker version ID; record the current
   active version ID for rollback. Confirm the candidate was uploaded, not
   deployed, and that its commit matches the locally verified code. The preview
   may not have access to live data under the existing CORS policy.
2. With explicit authorization, promote the exact candidate at 100% in the
   Workers dashboard (Deployments), not a fresh build.
3. Confirm the active version and smoke-test Explorer, Rankings and Compare,
   live data loading, representative metrics and browser errors. Record the
   commit, version and results in the release record or PR.
4. For a material regression, restore the previous known-good version via
   Cloudflare rollback controls; verify production again.

## Public dataset

Use the populated `pipeline/data_out/` or another explicitly validated full
release. Preserve private source changes separately with `chewing-distance data push`.

```sh
chewing-distance validate --data-dir pipeline/data_out
chewing-distance publish --data-dir pipeline/data_out --dry-run
# Only after explicit approval of the exact candidate digest printed above:
chewing-distance publish --data-dir pipeline/data_out --expected-release <digest>
```

Record candidate and previous index hashes, validation and site IDs/count.
Ensure every prior site ID remains, referenced graph/POI files exist, and
metric and collection metadata agree. Do not skip validation, publish a partial
preview or delete stale objects in a normal release. The production publisher
checks the authoritative R2 index, refuses lost IDs or altered immutable objects,
and backs up the previous index and mutable metadata under the ignored
`pipeline/cache/release-backups/` directory before writing. Keep this backup
and prior hashed artifacts. A dry run validates and compares without uploading;
the approved digest covers every candidate upload payload. Do not modify the
candidate directory during validation or publication. The optional local
`metrics_arrivals.json` sidecar is not yet published.

Verify the public index, collection/metric files and representative hashed graph
and POI URLs; smoke-test the app. Record results and allow for cache propagation.
If a metadata/index write fails or a rollback is needed, inspect the live
release and restore the backed-up top-level JSON objects via the R2 dashboard
or an authorized R2 client, preserving cache headers and uploading index.json
last. Retain all prior hashed objects. Rolling top-level JSON files are not an atomic multi-object
transaction; do not publish concurrently. See [coverage validation](../research/GOALS.md).
