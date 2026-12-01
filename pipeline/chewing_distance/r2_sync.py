"""Incremental Cloudflare R2 publisher for v2.1 monolithic and v3.0 split multi-domain datasets."""

from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = PACKAGE_DIR.parent
PROJECT_ROOT = PIPELINE_DIR.parent
DEFAULT_DATA_DIR = PIPELINE_DIR / "data_out"

DEFAULT_R2_ACCOUNT_ID = "c5acf6f266d5686a2433e920d9a639ea"
DEFAULT_R2_BUCKET = "chewing-distance-data"
DEFAULT_R2_PUBLIC_URL = "https://data.chewing.dxli.dev"

INDEX_CACHE_CONTROL = "public, max-age=60, s-maxage=300, stale-while-revalidate=600"
SITE_CACHE_CONTROL = "public, max-age=300, s-maxage=3600, stale-while-revalidate=86400"
IMMUTABLE_SITE_CACHE_CONTROL = "public, max-age=31536000, immutable"

TOP_LEVEL_META_FILES: tuple[str, ...] = (
    "collections.json",
    "taxonomy.json",
    "metrics_groups.json",
    "metrics_types.json",
)
MANAGED_TOP_LEVEL_KEYS = frozenset({"index.json", *TOP_LEVEL_META_FILES})


@dataclass
class R2SyncSummary:
    total_local: int
    uploaded: int
    skipped_unchanged: int
    deleted: int
    bytes_uploaded: int
    dry_run: bool


def _strip_matching_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    return val


def load_env_file(env_path: Path | None = None) -> None:
    """Populate `os.environ` from `.env.r2` without overwriting existing vars."""
    candidates = [env_path] if env_path is not None else [PROJECT_ROOT / ".env.r2"]
    for path in candidates:
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = _strip_matching_quotes(val.strip())
            if key and key not in os.environ:
                os.environ[key] = val


def _collect_local_files(data_dir: Path) -> tuple[list[tuple[str, Path]], tuple[str, Path]]:
    """
    Collect pre-index JSON artifacts (top-level metadata, v2 `sites/<id>.json` + hashed keys,
    and v3 `sites/<id>/graph.json` + `pois.<dom>.json` + virtual hashed keys) alongside `index.json`.
    """
    index_path = data_dir / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.json at {index_path}")

    hashes_by_id: dict[str, str] = {}
    graph_hashes_by_id: dict[str, str] = {}
    poi_hashes_by_id: dict[str, dict[str, str]] = {}

    try:
        idx_obj = json.loads(index_path.read_text(encoding="utf-8"))
        if isinstance(idx_obj, dict):
            for row in idx_obj.get("sites") or []:
                if isinstance(row, dict):
                    sid = str(row.get("id") or "").strip()
                    if not sid:
                        continue
                    hval = str(row.get("hash") or "").strip()
                    if hval:
                        hashes_by_id[sid] = hval
                    ghval = str(row.get("graph_hash") or "").strip()
                    if ghval:
                        graph_hashes_by_id[sid] = ghval
                    ph_raw = row.get("poi_hashes")
                    if isinstance(ph_raw, dict):
                        poi_hashes_by_id[sid] = {
                            str(dom).strip(): str(ph).strip()
                            for dom, ph in ph_raw.items()
                            if str(dom).strip() and str(ph).strip()
                        }
    except (OSError, json.JSONDecodeError):
        pass

    seen_keys: set[str] = set()
    pre_index_files: list[tuple[str, Path]] = []

    for meta_name in TOP_LEVEL_META_FILES:
        meta_path = data_dir / meta_name
        if meta_path.is_file() and meta_name not in seen_keys:
            seen_keys.add(meta_name)
            pre_index_files.append((meta_name, meta_path))

    sites_dir = data_dir / "sites"
    if sites_dir.is_dir():
        # v2 monolithic bundles (`sites/<id>.json` + virtual `sites/<id>.<hash>.json`)
        for site_path in sorted(sites_dir.glob("*.json")):
            if not site_path.is_file():
                continue
            plain_key = f"sites/{site_path.name}"
            if plain_key not in seen_keys:
                seen_keys.add(plain_key)
                pre_index_files.append((plain_key, site_path))

            if "." not in site_path.stem:
                hval = hashes_by_id.get(site_path.stem)
                if hval:
                    hashed_key = f"sites/{site_path.stem}.{hval}.json"
                    if hashed_key not in seen_keys and not (sites_dir / f"{site_path.stem}.{hval}.json").is_file():
                        seen_keys.add(hashed_key)
                        pre_index_files.append((hashed_key, site_path))

        # v3 split bundles (`sites/<id>/graph.json`, `sites/<id>/pois.<dom>.json`, + virtual hashed keys)
        for sub_dir in sorted(p for p in sites_dir.iterdir() if p.is_dir()):
            sid = sub_dir.name
            for f_path in sorted(sub_dir.glob("*.json")):
                if not f_path.is_file():
                    continue
                fname = f_path.name
                plain_key = f"sites/{sid}/{fname}"
                if plain_key not in seen_keys:
                    seen_keys.add(plain_key)
                    pre_index_files.append((plain_key, f_path))

                if fname == "graph.json":
                    ghval = graph_hashes_by_id.get(sid)
                    if ghval:
                        v_graph_key = f"sites/{sid}/graph.{ghval}.json"
                        if v_graph_key not in seen_keys and not (sub_dir / f"graph.{ghval}.json").is_file():
                            seen_keys.add(v_graph_key)
                            pre_index_files.append((v_graph_key, f_path))
                elif fname.startswith("pois.") and fname.endswith(".json"):
                    parts = fname.split(".")
                    if len(parts) == 3 and all(parts):
                        dom = parts[1]
                        phval = (poi_hashes_by_id.get(sid) or {}).get(dom)
                        if phval:
                            v_pois_key = f"sites/{sid}/pois.{dom}.{phval}.json"
                            if v_pois_key not in seen_keys and not (sub_dir / f"pois.{dom}.{phval}.json").is_file():
                                seen_keys.add(v_pois_key)
                                pre_index_files.append((v_pois_key, f_path))

    return pre_index_files, ("index.json", index_path)


def _check_complete_local_dataset(data_dir: Path, *, allow_partial: bool) -> None:
    """Guard against accidentally syncing a slim 3-fixture git checkout over a full R2 bucket."""
    if allow_partial:
        return
    index_path = data_dir / "index.json"
    expected_ids: list[str] = []
    seen_ids: set[str] = set()
    try:
        idx_obj = json.loads(index_path.read_text(encoding="utf-8"))
        if isinstance(idx_obj, dict):
            for row in idx_obj.get("sites") or []:
                if isinstance(row, dict):
                    sid = str(row.get("id") or "").strip()
                    if sid and sid not in seen_ids:
                        seen_ids.add(sid)
                        expected_ids.append(sid)
    except (OSError, json.JSONDecodeError):
        return

    if len(expected_ids) >= 50:
        sites_dir = data_dir / "sites"
        present_ids = [
            sid
            for sid in expected_ids
            if (sites_dir / f"{sid}.json").is_file() or (sites_dir / sid / "graph.json").is_file()
        ]
        if len(present_ids) < len(expected_ids):
            raise RuntimeError(
                f"Refusing to publish incomplete subset directory {data_dir} to R2: "
                f"found {len(present_ids)} of {len(expected_ids)} campus bundles locally "
                f"(pass allow_partial=True to override)."
            )


def _md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _release_ids(payload: bytes) -> set[str]:
    """Reject a malformed or empty production release inventory."""
    try:
        index = json.loads(payload)
        rows = index["sites"]
        ids = {row["id"] for row in rows}
        if not ids or len(ids) != len(rows) or index["count"] != len(rows):
            raise ValueError("empty, duplicate or inconsistent site inventory")
        if any(not isinstance(sid, str) or not sid for sid in ids):
            raise ValueError("invalid site ID")
        return ids
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Invalid production release index") from exc


def _production_baseline(client: Any, bucket: str, remote: dict[str, str], candidate: bytes) -> dict[str, bytes]:
    candidate_ids = _release_ids(candidate)
    if "index.json" not in remote:
        raise RuntimeError("Production index missing; refusing an unverified replacement")
    previous = {"index.json": client.get_object(Bucket=bucket, Key="index.json")["Body"].read()}
    missing = _release_ids(previous["index.json"]) - candidate_ids
    if missing:
        raise RuntimeError(f"Refusing to drop {len(missing)} published site(s): {', '.join(sorted(missing)[:10])}")
    for key in TOP_LEVEL_META_FILES:
        if key in remote:
            previous[key] = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    return previous


def _save_release_backup(previous: dict[str, bytes]) -> Path:
    digest = hashlib.sha256()
    for key, payload in sorted(previous.items()):
        digest.update(key.encode())
        digest.update(hashlib.sha256(payload).digest())
    backup = PIPELINE_DIR / "cache" / "release-backups" / digest.hexdigest()
    backup.mkdir(parents=True, exist_ok=True)
    for key, payload in previous.items():
        path = backup / key
        path.write_bytes(payload)
        if path.read_bytes() != payload:
            raise RuntimeError(f"Failed to verify rollback metadata: {key}")
    return backup


def _cache_control_for_key(key: str) -> str:
    if key == "index.json":
        return INDEX_CACHE_CONTROL
    if key in TOP_LEVEL_META_FILES:
        return SITE_CACHE_CONTROL
    if key.startswith("sites/") and key.endswith(".json"):
        rel = key[len("sites/") :]
        if "/" not in rel:
            parts = rel.split(".")
            if len(parts) >= 3 and parts[-1] == "json" and all(parts):
                return IMMUTABLE_SITE_CACHE_CONTROL
        else:
            sid, fname = rel.split("/", 1)
            if sid and "/" not in fname:
                parts = fname.split(".")
                if parts[0] == "graph" and len(parts) >= 3 and parts[-1] == "json" and all(parts):
                    return IMMUTABLE_SITE_CACHE_CONTROL
                if parts[0] == "pois" and len(parts) >= 4 and parts[-1] == "json" and all(parts):
                    return IMMUTABLE_SITE_CACHE_CONTROL
    return SITE_CACHE_CONTROL


def _list_remote_etags(client: Any, bucket: str) -> dict[str, str]:
    etags: dict[str, str] = {}
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for obj in page.get("Contents") or []:
            key = obj.get("Key")
            etag = (obj.get("ETag") or "").strip('"').lower()
            if key:
                etags[key] = etag
    return etags


def _build_s3_client(account_id: str, access_key_id: str, secret_access_key: str, workers: int) -> Any:
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError(
            "boto3 is required to publish to R2. Install it with `pip install boto3`."
        ) from exc

    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        region_name="auto",
        config=Config(
            retries={"max_attempts": 4, "mode": "standard"},
            max_pool_connections=max(10, workers),
        ),
    )


def sync_data_to_r2(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    *,
    account_id: str | None = None,
    bucket: str | None = None,
    access_key_id: str | None = None,
    secret_access_key: str | None = None,
    workers: int = 12,
    force: bool = False,
    delete_stale: bool = False,
    dry_run: bool = False,
    allow_partial: bool = False,
    client: Any = None,
) -> R2SyncSummary:
    """Upload changed/new JSON files in `data_dir` to R2 with JSON + Cache-Control headers.

    Uploads top-level metadata (`collections.json`, `taxonomy.json`, `metrics_groups.json`, `metrics_types.json`)
    and `sites/**` first, waits for all pre-index uploads to succeed before uploading
    `index.json`, then deletes stale remote keys when `delete_stale=True`.
    """
    data_path = Path(data_dir)
    load_env_file()

    resolved_account = account_id or os.environ.get("R2_ACCOUNT_ID") or DEFAULT_R2_ACCOUNT_ID
    resolved_bucket = bucket or os.environ.get("R2_BUCKET") or DEFAULT_R2_BUCKET

    production = resolved_bucket == DEFAULT_R2_BUCKET
    if production:
        if allow_partial or delete_stale:
            raise RuntimeError("Production releases must be complete and retain prior objects")
        from .validate import validate_data_dir

        report = validate_data_dir(data_path)
        if not report.ok:
            raise RuntimeError(f"Production validation failed: {'; '.join(report.errors[:5])}")
    if client is None:
        resolved_key = access_key_id or os.environ.get("R2_ACCESS_KEY_ID")
        resolved_secret = secret_access_key or os.environ.get("R2_SECRET_ACCESS_KEY")
        if not resolved_key or not resolved_secret:
            raise RuntimeError(
                "Missing R2_ACCESS_KEY_ID or R2_SECRET_ACCESS_KEY. "
                "Set them in environment variables or .env.r2 at the repo root."
            )
        client = _build_s3_client(resolved_account, resolved_key, resolved_secret, workers)

    pre_index_files, index_entry = _collect_local_files(data_path)
    _check_complete_local_dataset(data_path, allow_partial=allow_partial)

    all_local = [*pre_index_files, index_entry]
    remote_etags = _list_remote_etags(client, resolved_bucket)
    previous = (
        _production_baseline(client, resolved_bucket, remote_etags, index_entry[1].read_bytes())
        if production else {}
    )

    pre_index_to_upload: list[tuple[str, bytes, str]] = []
    index_to_upload: tuple[str, bytes, str] | None = None
    skipped = 0

    top_level_meta_set = frozenset(TOP_LEVEL_META_FILES)
    for key, path in pre_index_files:
        payload = path.read_bytes()
        if key in top_level_meta_set and b"\r\n" in payload:
            payload = payload.replace(b"\r\n", b"\n")
        if not force and remote_etags.get(key) == _md5_hex(payload):
            skipped += 1
            continue
        if production and _cache_control_for_key(key) == IMMUTABLE_SITE_CACHE_CONTROL:
            if key in remote_etags and remote_etags[key] != _md5_hex(payload):
                raise RuntimeError(f"Refusing to overwrite immutable object: {key}")
        pre_index_to_upload.append((key, payload, _cache_control_for_key(key)))

    idx_key, idx_path = index_entry
    idx_payload = idx_path.read_bytes()
    if b"\r\n" in idx_payload:
        idx_payload = idx_payload.replace(b"\r\n", b"\n")
    if not force and remote_etags.get(idx_key) == _md5_hex(idx_payload):
        skipped += 1
    else:
        index_to_upload = (idx_key, idx_payload, _cache_control_for_key(idx_key))

    local_keys = {k for k, _ in all_local}
    stale_keys = sorted(
        k
        for k in remote_etags
        if k not in local_keys and (k in MANAGED_TOP_LEVEL_KEYS or k.startswith("sites/"))
    )

    bytes_uploaded = sum(len(payload) for _, payload, _ in pre_index_to_upload) + (
        len(index_to_upload[1]) if index_to_upload else 0
    )
    uploaded_count = len(pre_index_to_upload) + (1 if index_to_upload else 0)

    def _put_one(item: tuple[str, bytes, str]) -> str:
        key, payload, cache_control = item
        response = client.put_object(
            Bucket=resolved_bucket,
            Key=key,
            Body=payload,
            ContentType="application/json",
            CacheControl=cache_control,
        )
        if production and (response.get("ETag") or "").strip('"').lower() != _md5_hex(payload):
            raise RuntimeError(f"Upload checksum verification failed: {key}")
        return key

    if not dry_run:
        if production and (pre_index_to_upload or index_to_upload):
            print(f"Previous release metadata saved to {_save_release_backup(previous)}")
        if pre_index_to_upload:
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                futures = [pool.submit(_put_one, item) for item in pre_index_to_upload]
                for fut in as_completed(futures):
                    fut.result()

        if index_to_upload is not None:
            _put_one(index_to_upload)

    deleted_count = 0
    if delete_stale and stale_keys:
        deleted_count = len(stale_keys)
        if not dry_run:
            for i in range(0, len(stale_keys), 1000):
                batch = [{"Key": k} for k in stale_keys[i : i + 1000]]
                resp = client.delete_objects(Bucket=resolved_bucket, Delete={"Objects": batch})
                errors = resp.get("Errors") or []
                if errors:
                    failed = ", ".join(f"{e.get('Key')}: {e.get('Message', e.get('Code'))}" for e in errors[:5])
                    raise RuntimeError(f"R2 delete_objects failed for {len(errors)} key(s): {failed}")

    return R2SyncSummary(
        total_local=len(all_local),
        uploaded=uploaded_count,
        skipped_unchanged=skipped,
        deleted=deleted_count,
        bytes_uploaded=bytes_uploaded,
        dry_run=dry_run,
    )
