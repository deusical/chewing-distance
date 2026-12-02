# Releases

Merging to main deploys the application, so merging requires maintainer
authorization. Syncing private source snapshots and publishing public data are
separate actions; publishing data always requires its own explicit authorization.

## Merge gate

Use a focused PR; verify branch protection requires the Release checks job (Python, secret scan, frontend
typecheck/unit tests/build/Storybook and browser checks). For app changes, inspect
the local application against the published live data before merging; use the
same-origin live-data development proxy. Resolve findings; squash-merge and delete the branch.
Seek independent review for substantive changes without imposing a second
human approval on a solo-maintained repository.

## Application

Cloudflare Workers Builds is the sole build and deploy mechanism. Its one trigger
builds main and runs `npx wrangler deploy`. Branch protection (strict Release checks,
squash merges only, administrators included) means the merged files are the ones CI
tested. Automatic PR previews are not required; do not widen public-data CORS or add
build triggers for them.

1. Merge one app PR at a time and let its build finish before merging the next.
2. The "Workers Builds: chewing-distance" check on the main commit reports the deploy.
   If it fails, production keeps the previous version.
3. After a substantive change, check Explorer, Rankings and Compare on the live site.
4. To roll back, run `npx wrangler rollback` (or use Deployments in the dashboard),
   check the site again, then revert the PR. The next merge deploys main, so do not
   leave a bad change there.

## Public dataset

Use the populated `pipeline/data_out/` or another explicitly validated full
release. Preserve private source changes separately with `chewing-distance data push`.

```sh
chewing-distance build-arrivals --data-dir pipeline/data_out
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
candidate directory during validation or publication. For v3 releases, generate
`metrics_arrivals.json` for all sites (without `--sites`). The publisher includes
it in the release digest, uploads it with the mutable metadata before the index,
and backs up any previous copy. A partial pilot is never publishable to production.
Once production has arrival metrics, subsequent releases must include a complete
validated sidecar. If a rollback predates the first arrival release, remove the
new sidecar when restoring that older release.
The v3 build also writes `catalog.json` and its immutable `curves/` files from
the index. The publisher uploads the curve files with the site objects and the
catalog with the mutable metadata, and refuses a release that drops a published
catalog. The app reads `catalog.json` when it exists and `index.json` otherwise,
so when restoring a release that predates the catalog, delete `catalog.json` too.

Verify the public index, collection/metric files and representative hashed graph
and POI URLs; smoke-test the app. Record results and allow for cache propagation.
If a metadata/index write fails or a rollback is needed, inspect the live
release and restore the backed-up top-level JSON objects via the R2 dashboard
or an authorized R2 client, preserving cache headers and uploading index.json
last. Retain prior hashed objects within the cleanup window below. Rolling top-level JSON files are not an atomic multi-object
transaction; do not publish concurrently. See [coverage validation](../research/GOALS.md).

### Storage cleanup

Site files are published only under their hashed keys. `chewing-distance prune`
lists, without changing anything, the R2 objects no retained release needs:
unhashed copies whose hashed twin holds the same bytes, and hashed site or curve
files that neither the live release nor a release backup in
`pipeline/cache/release-backups/` references. Unreferenced objects newer than 30
days (`--grace-days`) are kept so recent rollbacks still work. Top-level files and
unrecognised names are never deleted. Use `--report <file>` for the full lists.
Deleting is a separate, explicitly authorized step: rerun with `--apply <digest>`
from the approved dry run. It refuses if the list has changed, archives each
unreferenced object under `pipeline/cache/r2-archive/` before deleting, and
checks afterwards that every live object remains.
