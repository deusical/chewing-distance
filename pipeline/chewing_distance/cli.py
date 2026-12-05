"""Command-line interface (`chewing-distance`) for `validate`, `merge`, `build-v3`, `stats`, and `publish`."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .constants import MAX_POI_SNAP_M

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "web" / "public" / "data"
DEFAULT_DATA_OUT_DIR = PROJECT_ROOT / "pipeline" / "data_out"
DEFAULT_MANIFESTS_DIR = PROJECT_ROOT / "pipeline" / "manifests"
DEFAULT_MANIFEST_ALL_PATH = DEFAULT_MANIFESTS_DIR / "sites_manifest_all.json"
DEFAULT_BATCHES_WAVE2_DIR = PROJECT_ROOT / "pipeline" / "batches_wave2"
DEFAULT_R2_BUCKET = "chewing-distance-data"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chewing-distance",
        description="Chewing Distance pipeline CLI: validate, merge, build-v3, and inspect campus walkability data.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser(
        "validate",
        help="Validate index.json and site bundles (v2.1 or v3.0) topological and curve invariants.",
    )
    p_val.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Data directory containing index.json and sites/ (default: {DEFAULT_DATA_DIR})",
    )
    p_val.add_argument(
        "--max-preset-snap-m",
        type=float,
        default=350.0,
        help="Maximum allowed point-preset snap distance in meters (default: 350.0).",
    )
    p_val.add_argument(
        "--max-poi-snap-m",
        type=float,
        default=MAX_POI_SNAP_M,
        help=f"Maximum allowed POI snap distance in meters (default: {MAX_POI_SNAP_M}).",
    )
    p_val.add_argument(
        "--allow-subset",
        "--allow-missing-non-fixture",
        dest="allow_subset",
        action="store_true",
        help="Allow non-fixture campus bundles to be absent when validating a slim checkout.",
    )
    p_val.add_argument(
        "--json",
        action="store_true",
        help="Emit validation report as JSON.",
    )

    p_merge = sub.add_parser(
        "merge",
        help="Idempotently merge existing site bundles + completed Wave-2 shards into v2.1 index.json.",
    )
    p_merge.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Target output data directory (default: {DEFAULT_DATA_DIR})",
    )
    p_merge.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_ALL_PATH,
        help=f"Path to master manifest JSON (default: {DEFAULT_MANIFEST_ALL_PATH})",
    )
    p_merge.add_argument(
        "--batches-dir",
        type=Path,
        default=DEFAULT_BATCHES_WAVE2_DIR,
        help=f"Path to Wave-2 batches directory (default: {DEFAULT_BATCHES_WAVE2_DIR})",
    )
    p_merge.add_argument(
        "--existing-sites-dir",
        type=Path,
        default=None,
        help="Optional fallback sites/ directory to seed already-built Wave-1 bundles from.",
    )
    p_merge.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-conflate and overwrite existing site JSON files when Wave-2 shards exist.",
    )

    p_v3 = sub.add_parser(
        "build-v3",
        help="Build v3.0 split release (graph.json, pois.<domain>.json, metrics_groups.json, index.json).",
    )
    p_v3.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_OUT_DIR,
        help=f"Target v3 output data directory (default: {DEFAULT_DATA_OUT_DIR})",
    )
    p_v3.add_argument(
        "--source-sites-dir",
        type=Path,
        default=None,
        help="Optional source sites/ directory containing monolithic or split campus bundles.",
    )
    p_v3.add_argument(
        "--manifests-dir",
        type=Path,
        default=DEFAULT_MANIFESTS_DIR,
        help=f"Directory containing collections.json, taxonomy.json, and site manifests (default: {DEFAULT_MANIFESTS_DIR})",
    )
    p_v3.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional explicit manifest JSON path overriding merged collection manifests.",
    )

    p_arrivals = sub.add_parser(
        "build-arrivals",
        help="Generate local metrics_arrivals.json from an existing v3 split release (no publication).",
    )
    p_arrivals.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_OUT_DIR)
    p_arrivals.add_argument("--sites", type=str, default=None, help="Optional comma-separated site subset.")

    p_ingest = sub.add_parser(
        "ingest-v3",
        help="Build a v3 split release from cached source data for registered sites.",
    )
    p_ingest.add_argument(
        "--out",
        "--data-dir",
        dest="out",
        type=Path,
        default=DEFAULT_DATA_OUT_DIR,
        help=f"Target v3 output data directory (default: {DEFAULT_DATA_OUT_DIR})",
    )
    p_ingest.add_argument(
        "--sites",
        type=str,
        default=None,
        help="Optional comma-separated subset of site IDs to ingest (e.g. uc_berkeley,amherst).",
    )
    p_ingest.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Process-parallel worker count (default: min(os.cpu_count() or 4, 10)).",
    )
    p_ingest.add_argument(
        "--force",
        action="store_true",
        help="Force re-ingesting sites even if already present in output directory.",
    )
    p_ingest.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Raw cache directory (default: pipeline/cache/v3, or an explicitly configured shared cache).",
    )
    p_ingest.add_argument(
        "--v2-bundles-dir",
        type=Path,
        default=None,
        help="Optional path to extracted v2.1 bundles directory.",
    )
    p_ingest.add_argument(
        "--manifests-dir",
        type=Path,
        default=DEFAULT_MANIFESTS_DIR,
        help=f"Directory containing site manifests (default: {DEFAULT_MANIFESTS_DIR}).",
    )
    p_ingest.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional explicit manifest JSON path.",
    )
    p_ingest.add_argument(
        "--reuse-graphs",
        dest="reuse_graphs",
        action="store_true",
        default=True,
        help="Reuse cached compressed street graphs and border/preset snaps (default: True).",
    )
    p_ingest.add_argument(
        "--no-reuse-graphs",
        dest="reuse_graphs",
        action="store_false",
        help="Disable reusing cached street graphs.",
    )
    p_ingest.add_argument(
        "--rebuild-graphs",
        dest="rebuild_graphs",
        action="store_true",
        default=False,
        help="Force recomputing and re-caching compressed graphs for all sites.",
    )

    p_fetch = sub.add_parser(
        "fetch",
        help="Idempotently fetch raw 5km OSM, Overture, Foursquare, and AllThePlaces data into raw cache.",
    )
    p_fetch.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to campus manifest JSON (e.g. pipeline/manifests/sites_manifest_all.json).",
    )
    p_fetch.add_argument(
        "--sites",
        type=str,
        default=None,
        help="Optional comma-separated subset of site IDs to fetch (e.g. uc_berkeley,williams).",
    )
    p_fetch.add_argument(
        "--sources",
        type=str,
        default="osm,overture,fsq,atp",
        help="Comma-separated data sources to fetch (default: osm,overture,fsq,atp).",
    )
    p_fetch.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Target raw directory for per-site data (default: pipeline/cache/v3/raw).",
    )
    p_fetch.add_argument(
        "--force",
        action="store_true",
        help="Force re-fetch even if raw files and meta match.",
    )

    p_update = sub.add_parser(
        "update",
        help="Run end-to-end update: fetch -> ingest-v3 -> validate.",
    )
    p_update.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to campus manifest JSON (e.g. pipeline/manifests/sites_manifest_all.json).",
    )
    p_update.add_argument(
        "--sites",
        type=str,
        default=None,
        help="Optional comma-separated subset of site IDs to update.",
    )
    p_update.add_argument(
        "--sources",
        type=str,
        default="osm,overture,fsq,atp",
        help="Comma-separated data sources to fetch (default: osm,overture,fsq,atp).",
    )
    p_update.add_argument(
        "--data-dir",
        "--out",
        dest="data_dir",
        type=Path,
        default=DEFAULT_DATA_OUT_DIR,
        help=f"Target v3 output data directory (default: {DEFAULT_DATA_OUT_DIR}).",
    )
    p_update.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Raw cache directory for per-site data.",
    )
    p_update.add_argument(
        "--force",
        action="store_true",
        help="Force re-fetch and re-ingest.",
    )
    p_update.add_argument(
        "--publish",
        action="store_true",
        help="Deprecated: publish separately after validating the complete release.",
    )
    p_update.add_argument(
        "--bucket",
        default=None,
        help="Target R2 bucket name for publish.",
    )
    p_update.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Worker count for ingest.",
    )

    p_data = sub.add_parser("data", help="Sync private source data (manifests, research, curated bundles) with R2.")
    data_sub = p_data.add_subparsers(dest="data_command", required=True)
    p_pull = data_sub.add_parser("pull", help="Download and verify source data into this checkout.")
    p_pull.add_argument("--snapshot", default=None, help="Snapshot id to restore (default: latest).")
    p_pull.add_argument("--force", action="store_true", help="Overwrite unpushed local changes.")
    data_sub.add_parser("push", help="Upload local source data as a new snapshot.")

    p_stats = sub.add_parser(
        "stats",
        help="Print national leaderboard and summary statistics from index.json.",
    )
    p_stats.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Data directory containing index.json (default: {DEFAULT_DATA_DIR})",
    )
    p_stats.add_argument(
        "--top",
        type=int,
        default=15,
        help="Number of top campuses to display (default: 15).",
    )
    p_stats.add_argument(
        "--json",
        action="store_true",
        help="Emit summary statistics as JSON.",
    )

    p_pub = sub.add_parser(
        "publish",
        help="Validate and incrementally upload index.json + site bundles to Cloudflare R2.",
    )
    p_pub.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_OUT_DIR,
        help=f"Data directory containing index.json and sites/ (default: {DEFAULT_DATA_OUT_DIR})",
    )
    p_pub.add_argument(
        "--bucket",
        default=None,
        help=f"Target R2 bucket name (default: R2_BUCKET env or {DEFAULT_R2_BUCKET}).",
    )
    p_pub.add_argument(
        "--workers",
        type=int,
        default=12,
        help="Parallel upload worker threads (default: 12).",
    )
    p_pub.add_argument(
        "--skip-validate",
        action="store_true",
        help="Skip validation for non-production test buckets only.",
    )
    p_pub.add_argument(
        "--force",
        action="store_true",
        help="Re-upload all JSONs even when remote ETag/MD5 matches.",
    )
    p_pub.add_argument(
        "--delete",
        action="store_true",
        help="Delete stale managed keys in non-production test buckets only.",
    )
    p_pub.add_argument(
        "--dry-run",
        action="store_true",
        help="Show how many files would upload/skip/delete without mutating R2.",
    )
    p_pub.add_argument(
        "--expected-release",
        help="Approved candidate SHA-256 from a dry run (required for production writes).",
    )

    p_prune = sub.add_parser(
        "prune",
        help="List (default) or delete R2 objects no retained release references.",
    )
    p_prune.add_argument(
        "--bucket",
        default=None,
        help=f"R2 bucket name (default: R2_BUCKET env or {DEFAULT_R2_BUCKET}).",
    )
    p_prune.add_argument(
        "--grace-days",
        type=int,
        default=30,
        help="Keep unreferenced objects newer than this many days (default: 30).",
    )
    p_prune.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Write the full key lists to this JSON file.",
    )
    p_prune.add_argument(
        "--apply",
        metavar="DIGEST",
        default=None,
        help="Delete, after archiving, exactly the objects of the approved dry run with this digest.",
    )

    return parser


def _cmd_validate(args: argparse.Namespace) -> int:
    from .validate import validate_data_dir

    report = validate_data_dir(
        args.data_dir,
        max_preset_snap_m=args.max_preset_snap_m,
        max_poi_snap_m=args.max_poi_snap_m,
        allow_subset=bool(getattr(args, "allow_subset", False)),
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": report.ok,
                    "sites_checked": report.sites_checked,
                    "total_pois": report.total_pois,
                    "total_nodes": report.total_nodes,
                    "total_edges": report.total_edges,
                    "errors": report.errors,
                    "warnings": report.warnings,
                },
                indent=2,
            )
        )
    else:
        status = "PASS" if report.ok else "FAIL"
        print(
            f"[{status}] Validated {report.sites_checked} campuses in {args.data_dir} "
            f"(POIs={report.total_pois:,}, nodes={report.total_nodes:,}, super-edges={report.total_edges:,})"
        )
        for err in report.errors:
            print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if report.ok else 1


def _cmd_merge(args: argparse.Namespace) -> int:
    from .merge_all import merge_all_sites

    payload = merge_all_sites(
        output_data_dir=args.data_dir,
        manifest_path=args.manifest,
        batches_wave2_dir=args.batches_dir,
        existing_sites_dir=args.existing_sites_dir,
        overwrite_existing=args.overwrite,
    )
    print(
        f"Merged {payload['count']} campuses into {args.data_dir / 'index.json'} "
        f"(schema_version={payload['schema_version']})."
    )
    for rank, row in enumerate(payload["sites"][:10], start=1):
        per_1k = (
            f"{row['border_10m_per_1k']:5.1f}"
            if row.get("border_10m_per_1k") is not None
            else "  N/A"
        )
        print(
            f"  #{rank:2d} {row['short_name']:<18s} "
            f"Border 10m: {row['border_10m_broad']:4d} ({row['border_10m_strict']:4d} strict) | "
            f"Center 10m: {row['point_10m_broad']:4d} | "
            f"Per 1k UG: {per_1k}"
        )
    return 0


def _cmd_build_v3(args: argparse.Namespace) -> int:
    from .merge_all import build_v3_split_release

    payload = build_v3_split_release(
        data_dir=args.data_dir,
        source_sites_dir=args.source_sites_dir,
        manifests_dir=args.manifests_dir,
        manifest_path=args.manifest,
    )
    print(
        f"Built v{payload['schema_version']} split release for {payload['count']} campuses "
        f"in {args.data_dir} (index.json + metrics_groups.json + split sites/)."
    )
    for rank, row in enumerate(payload["sites"][:10], start=1):
        per_1k = (
            f"{row['border_10m_per_1k']:5.1f}"
            if row.get("border_10m_per_1k") is not None
            else "  N/A"
        )
        doms = ",".join(row.get("poi_hashes", {}).keys())
        print(
            f"  #{rank:2d} {row['short_name']:<18s} [{row['collection']}] "
            f"Border 10m: {row['border_10m_broad']:4d} ({row['border_10m_strict']:4d} strict) | "
            f"Center 10m: {row['point_10m_broad']:4d} | "
            f"Per 1k UG: {per_1k} | Domains: {doms}"
        )
    return 0


def _cmd_build_arrivals(args: argparse.Namespace) -> int:
    from .arrivals import write_arrivals

    ids = [s.strip() for s in args.sites.split(",") if s.strip()] if args.sites else None
    try:
        path = write_arrivals(args.data_dir, site_ids=ids)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Arrival generation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {path} ({path.stat().st_size:,} bytes).")
    return 0


def _cmd_ingest_v3(args: argparse.Namespace) -> int:
    from .ingest_v3 import ingest_v3

    site_list = (
        [s.strip() for s in args.sites.split(",") if s.strip()]
        if args.sites
        else None
    )
    res = ingest_v3(
        out_dir=args.out,
        site_ids=site_list,
        workers=args.workers,
        force=args.force,
        cache_dir=args.cache_dir,
        v2_bundles_dir=args.v2_bundles_dir,
        manifests_dir=args.manifests_dir,
        manifest_path=getattr(args, "manifest", None),
        reuse_graphs=(not args.rebuild_graphs if args.rebuild_graphs else args.reuse_graphs),
        rebuild_graphs=args.rebuild_graphs,
    )
    print(
        f"\nIngest v3 complete for {res['index']['count']} sites in {args.out} "
        f"({res['elapsed_s']:.1f}s)."
    )
    return 0


def _cmd_fetch(args: argparse.Namespace) -> int:
    from .fetch import DEFAULT_RAW_DIR, fetch_sites

    site_ids = [s.strip() for s in args.sites.split(",") if s.strip()] if args.sites else None
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    raw_dir = args.raw_dir or DEFAULT_RAW_DIR

    results = fetch_sites(
        manifest_path=args.manifest,
        site_ids=site_ids,
        sources=sources,
        raw_dir=raw_dir,
        force=args.force,
    )
    print(
        f"Fetch complete: {results['total_sites']} sites "
        f"({results['cached_count']} cached/skipped, {results['fetched_count']} fetched) "
        f"into {raw_dir}"
    )
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    if args.publish:
        print("Build and validate first; publish separately using the publish command.", file=sys.stderr)
        return 1
    from .fetch import DEFAULT_RAW_DIR, fetch_sites
    from .ingest_v3 import ingest_v3
    from .validate import validate_data_dir

    site_ids = [s.strip() for s in args.sites.split(",") if s.strip()] if args.sites else None
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    raw_dir = args.raw_dir or DEFAULT_RAW_DIR

    # 1. Fetch
    print(f"=== Step 1/3: Fetching data for {args.manifest.name} ===")
    fetch_res = fetch_sites(
        manifest_path=args.manifest,
        site_ids=site_ids,
        sources=sources,
        raw_dir=raw_dir,
        force=args.force,
    )
    print(
        f"Fetch finished: {fetch_res['cached_count']} cached, {fetch_res['fetched_count']} fetched."
    )

    # 2. Ingest
    print(f"\n=== Step 2/3: Ingesting into {args.data_dir} ===")
    cache_root = raw_dir.parent if raw_dir.name == "raw" else raw_dir
    ingest_v3(
        out_dir=args.data_dir,
        site_ids=site_ids,
        manifest_path=args.manifest,
        cache_dir=cache_root,
        force=args.force,
        workers=args.workers,
    )

    # 3. Validate
    print(f"\n=== Step 3/3: Validating {args.data_dir} ===")
    report = validate_data_dir(args.data_dir, allow_subset=bool(site_ids))
    if not report.ok:
        print(f"Validation FAILED with {len(report.errors)} errors:", file=sys.stderr)
        for err in report.errors:
            print(f"  ERROR: {err}", file=sys.stderr)
        return 1
    print(f"Validation PASSED ({report.sites_checked} campuses).")

    return 0


def _cmd_data(args: argparse.Namespace) -> int:
    from . import source_data

    try:
        if args.data_command == "push":
            snap = source_data.push()
        else:
            snap = source_data.pull(snapshot=args.snapshot, force=args.force)
    except source_data.SourceDataError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"{args.data_command}: snapshot {snap['id']} ({len(snap['files'])} files)")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    index_path = args.data_dir / "index.json"
    if not index_path.exists():
        print(f"Missing index.json at {index_path}", file=sys.stderr)
        return 1

    idx = json.loads(index_path.read_text(encoding="utf-8"))
    sites: list[dict[str, Any]] = idx.get("sites") or []
    if not sites:
        print("No sites found in index.json", file=sys.stderr)
        return 1

    b10 = [int(s["border_10m_broad"]) for s in sites]
    p10 = [int(s["point_10m_broad"]) for s in sites]
    indie = [float(s["indie_pct_10m"]) for s in sites]
    total_pool = sum(int(s["total_pool_pois"]) for s in sites)

    summary = {
        "schema_version": idx.get("schema_version"),
        "campuses": len(sites),
        "total_pool_pois_across_campuses": total_pool,
        "border_10m_broad_median": round(statistics.median(b10), 1),
        "border_10m_broad_mean": round(statistics.mean(b10), 1),
        "point_10m_broad_median": round(statistics.median(p10), 1),
        "mean_indie_pct_10m": round(statistics.mean(indie), 1),
        "top_by_border_10m": [
            {
                "id": s["id"],
                "short_name": s["short_name"],
                "border_10m_broad": s["border_10m_broad"],
                "border_10m_strict": s["border_10m_strict"],
                "point_10m_broad": s["point_10m_broad"],
                "border_10m_per_1k": s["border_10m_per_1k"],
                "indie_pct_10m": s["indie_pct_10m"],
            }
            for s in sites[: args.top]
        ],
    }

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    print(
        f"Chewing Distance v{summary['schema_version']} — {summary['campuses']} Campuses "
        f"({total_pool:,} conflated site-POIs)"
    )
    print(
        f"  Median 10-min walk (Border): {summary['border_10m_broad_median']} "
        f"(mean {summary['border_10m_broad_mean']}) | "
        f"Median 10-min walk (Center): {summary['point_10m_broad_median']} | "
        f"Mean Indie Share: {summary['mean_indie_pct_10m']}%"
    )
    print(f"\nTop {min(args.top, len(sites))} Campuses by 10-Minute Border Walk (Broad Eats):")
    for rank, s in enumerate(sites[: args.top], start=1):
        per_1k = (
            f"{s['border_10m_per_1k']:5.1f}"
            if s.get("border_10m_per_1k") is not None
            else "  N/A"
        )
        print(
            f"  {rank:2d}. {s['short_name']:<20s} ({s['city']}, {s['state']})  "
            f"Border 10m: {s['border_10m_broad']:4d} ({s['border_10m_strict']:4d} strict)  "
            f"Center 10m: {s['point_10m_broad']:4d}  "
            f"Per 1k: {per_1k}  "
            f"Indie: {s['indie_pct_10m']:4.1f}%"
        )
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    from .r2_sync import load_env_file, sync_data_to_r2

    load_env_file()
    bucket = args.bucket or os.environ.get("R2_BUCKET") or DEFAULT_R2_BUCKET
    production = bucket == DEFAULT_R2_BUCKET
    if production and args.skip_validate:
        print("ERROR: Production publication cannot skip validation.", file=sys.stderr)
        return 1
    # The production publisher always performs full validation at its boundary.
    if not production and not args.skip_validate:
        from .validate import validate_data_dir

        report = validate_data_dir(args.data_dir)
        if not report.ok:
            print(
                f"[FAIL] Validation failed ({len(report.errors)} errors); aborting R2 publish.",
                file=sys.stderr,
            )
            for err in report.errors[:20]:
                print(f"  ERROR: {err}", file=sys.stderr)
            return 1
        print(
            f"[PASS] Validated {report.sites_checked} campuses "
            f"(POIs={report.total_pois:,}, nodes={report.total_nodes:,})."
        )

    try:
        summary = sync_data_to_r2(
            args.data_dir,
            bucket=bucket,
            workers=args.workers,
            force=args.force,
            delete_stale=args.delete,
            dry_run=args.dry_run,
            expected_release=args.expected_release,
        )
    except (RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    tag = "[DRY RUN] " if summary.dry_run else ""
    mb = summary.bytes_uploaded / (1024 * 1024)
    print(
        f"{tag}R2 sync complete: {summary.uploaded} uploaded ({mb:.2f} MiB), "
        f"{summary.skipped_unchanged} unchanged skipped, "
        f"{summary.deleted} deleted (total local: {summary.total_local})."
    )
    return 0


def _cmd_prune(args: argparse.Namespace) -> int:
    from .r2_prune import prune_r2
    from .r2_sync import DEFAULT_R2_ACCOUNT_ID, _build_s3_client, load_env_file

    load_env_file()
    key, secret = os.environ.get("R2_ACCESS_KEY_ID"), os.environ.get("R2_SECRET_ACCESS_KEY")
    if not key or not secret:
        print("ERROR: Missing R2_ACCESS_KEY_ID or R2_SECRET_ACCESS_KEY.", file=sys.stderr)
        return 1
    bucket = args.bucket or os.environ.get("R2_BUCKET") or DEFAULT_R2_BUCKET
    client = _build_s3_client(os.environ.get("R2_ACCOUNT_ID") or DEFAULT_R2_ACCOUNT_ID, key, secret, 8)
    try:
        plan, summary = prune_r2(client, bucket, expected=args.apply, grace_days=args.grace_days)
    except (RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.report:
        args.report.write_text(json.dumps({
            "bucket": bucket, **summary,
            "duplicates": plan.duplicates, "unreferenced": plan.unreferenced,
            "retained_in_grace": plan.retained, "kept_unknown": plan.kept_unknown,
        }, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if args.apply is None:
        print("[DRY RUN] Nothing deleted. Review the list, then rerun with --apply <digest>.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "validate":
        return _cmd_validate(args)
    if args.command == "merge":
        return _cmd_merge(args)
    if args.command == "build-v3":
        return _cmd_build_v3(args)
    if args.command == "build-arrivals":
        return _cmd_build_arrivals(args)
    if args.command == "ingest-v3":
        return _cmd_ingest_v3(args)
    if args.command == "fetch":
        return _cmd_fetch(args)
    if args.command == "update":
        return _cmd_update(args)
    if args.command == "data":
        return _cmd_data(args)
    if args.command == "stats":
        return _cmd_stats(args)
    if args.command == "publish":
        return _cmd_publish(args)
    if args.command == "prune":
        return _cmd_prune(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
