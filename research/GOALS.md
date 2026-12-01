# Coverage goals in a coding agent

Use this workflow when the user requests a collection, a set of sites, or more coverage.
It uses the same research inventory and validation as the RWS adapter. No external
supervisor is required for an interactive agent session.

Example goal:

> Expand Chewing Distance to cover all major US passenger airports. Establish a
> defensible definition and authoritative inventory, research and validate the
> footprints and walking origins, and build the new sites into the full local
> dataset. Continue until the target is covered or the remaining blockers are
> documented. Keep existing sites intact. Use parallel research workers.

The deliverable is a complete, validated **local** release in the project's
populated `pipeline/data_out/` directory, along with the research records and
manifest changes in the working checkout. A PR, push, deployment, and R2
publication are separate, optional tasks requiring explicit instruction.

## Research loop

1. Read the repository guide and research/README.md. Check the branch, the current
   manifests, inventories, and release index. Use an isolated data branch if
   unrelated work is in progress. Identify the populated local data and cache
   directories before starting; a new worktree has neither by default.
2. Reuse or create research/targets/<id>/target.json. Define the geographic scope,
   inclusion and exclusion criteria, finite or open mode, collection display
   settings, and optional attributes. Keep source evidence in the inventory.
3. Request the next turn for that target. From the repository root in PowerShell:

   ```powershell
   '{"operation":"prepare","targetId":"bay_area_tech"}' | python research/adapter.py
   ```

   The result supplies a research prompt and context. Research with web sources
   and the supplied OSM/Overture candidates. For a completion turn, partition
   the returned site IDs into disjoint worker assignments, preserving the
   candidates for each site. For discovery, assign complementary research
   approaches and deduplicate their results. The lead agent combines the
   findings into one reply for the prepared context. Only the lead agent writes
   shared inventory and manifests. Do not call prepare repeatedly to reserve
   concurrent batches: it does not reserve sites.
4. Submit the research reply to the adapter via stdin as a JSON object with
   operation "finish", a unique cycleId, the exact context from prepare, and
   response (the reply text containing the JSON). Use UTF-8; a request file plus
   Python subprocess input is suitable for large replies. If the adapter asks
   for a correction, reuse that cycle ID and context. Do not circumvent failed
   checks. Save the inventory after each successful turn and inspect its diff.
5. Continue until the requested batch size is met, an authoritative finite list
   is accounted for, or open discovery finds no new qualifying sites. Record
   missing and ambiguous sites as needs_review; never treat them as built.
   Revisit a review item only if new evidence can resolve its specific issue.

## Build and verify

6. Check that new manifest IDs are unique, collection membership is correct,
   and existing IDs and unrelated collections are preserved. Run
   `python -m pytest tests/test_coverage.py -q`.
7. Fetch and build only the new or changed done sites first:

   ```powershell
   $env:PYTHONPATH = "pipeline"
   python -m chewing_distance.cli update --manifest pipeline/manifests/sites_manifest_<collection>.json --sites <comma-separated-ids> --data-dir pipeline/cache/coverage-preview
   ```

   Use the actual file name and IDs. Inspect the generated graphs, points,
   counts and validation output. Return failed sites to review with the error.
8. Integrate the successful sites into the populated local release, normally
   `pipeline/data_out/` in the primary project checkout. Use the full registered
   manifests and actual release/cache paths (absolute paths when using an
   isolated worktree). Before updating it, snapshot the existing index IDs and
   verify all are registered in this branch. Reuse the existing raw cache for
   the incremental build:

   ```powershell
   python -m chewing_distance.cli update --manifest pipeline/manifests/sites_manifest_<collection>.json --sites <comma-separated-ids> --data-dir <full-release-dir> --raw-dir <populated-raw-cache-dir>
   python -m chewing_distance.cli validate --data-dir <full-release-dir>
   ```

   Verify every baseline ID and every successfully added ID is in the new
   index, each has its complete bundle, and collection membership and metrics
   include the new sites. Run validation without subset allowances. A count
   alone is insufficient. A preview build is not the final deliverable.
9. Report the actual local release path, discovered/done/built/review/excluded
   counts, validation results, and remaining issues. Leave the updated site
   definitions and research evidence available locally for the next session.
   Do not open a PR, push commits, or publish to R2 as part of a normal data
   goal. These are separately requested actions.

The agent can resume from the on-disk target, inventory, rounds, manifests and
build artifacts in another conversation. An open target can saturate without
proving exhaustive coverage; report that distinction.

## Source data

Targets, inventories and manifests are not in Git. Run `chewing-distance data pull` before starting
and `chewing-distance data push` when the research records are in a good state. If `push` reports
that the remote moved, pull into another checkout and merge there; never overwrite it.
