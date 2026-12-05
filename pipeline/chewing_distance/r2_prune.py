"""Find and remove published R2 objects that no retained release needs.

Dry run by default. An object is deletable when it is either:
  - a duplicate: an unhashed `sites/<id>/graph.json` or `pois.<dom>.json`
    whose referenced hashed copy holds the same bytes, or
  - unreferenced: a hashed site or curve file that neither the live release
    nor any locally backed-up release references, and is older than the grace
    period (default 30 days), so recent rollbacks stay possible.

Top-level files and anything with an unrecognised name are never deleted.
Applying requires the digest of an approved dry run; unreferenced objects are
downloaded and verified into a local archive before anything is deleted.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .r2_sync import PIPELINE_DIR

GRACE_DAYS = 30
_PLAIN = re.compile(r"sites/[^/]+/(?:graph|pois\.[a-z0-9_]+)\.json")
_HASHED = re.compile(r"(sites/[^/]+/(?:graph|pois\.[a-z0-9_]+)|curves/[a-z0-9_]+)\.[0-9a-f]+\.json")


@dataclass
class PrunePlan:
    duplicates: list[str] = field(default_factory=list)
    unreferenced: list[str] = field(default_factory=list)
    retained: dict[str, str] = field(default_factory=dict)  # key -> date it becomes eligible
    kept_unknown: list[str] = field(default_factory=list)
    referenced: int = 0
    sizes: dict[str, int] = field(default_factory=dict)

    @property
    def deletions(self) -> list[str]:
        return sorted([*self.duplicates, *self.unreferenced])

    def digest(self, etags: dict[str, str]) -> str:
        h = hashlib.sha256()
        for key in self.deletions:
            h.update(f"{key}\0{etags[key]}\n".encode())
        return h.hexdigest()

    def summary(self, etags: dict[str, str]) -> dict[str, Any]:
        size = lambda keys: sum(self.sizes[k] for k in keys)  # noqa: E731
        return {
            "referenced": self.referenced,
            "duplicates": {"count": len(self.duplicates), "bytes": size(self.duplicates)},
            "unreferenced": {"count": len(self.unreferenced), "bytes": size(self.unreferenced)},
            "retained_in_grace": {"count": len(self.retained), "bytes": size(self.retained),
                                  "eligible_from": min(self.retained.values(), default=None)},
            "kept_unknown": len(self.kept_unknown),
            "digest": self.digest(etags),
        }


def referenced_keys(index: dict[str, Any], catalog: dict[str, Any] | None) -> set[str]:
    """Object keys a release's index and catalog point readers to."""
    keys: set[str] = set()
    for row in index.get("sites") or []:
        sid = row["id"]
        if row.get("graph_hash"):
            keys.add(f"sites/{sid}/graph.{row['graph_hash']}.json")
            for dom, digest in (row.get("poi_hashes") or {}).items():
                keys.add(f"sites/{sid}/pois.{dom}.{digest}.json")
        elif row.get("hash"):  # v2 monolithic bundle; a v3 row's composite `hash` names no object
            keys.add(f"sites/{sid}.{row['hash']}.json")
    for collection, digest in ((catalog or {}).get("curves") or {}).items():
        keys.add(f"curves/{collection}.{digest}.json")
    return keys


def plan_prune(
    objects: dict[str, dict[str, Any]],
    releases: list[tuple[dict[str, Any], dict[str, Any] | None]],
    *,
    now: datetime,
    grace_days: int = GRACE_DAYS,
) -> PrunePlan:
    """`objects` maps key -> {etag, size, modified}; `releases[0]` is the live release."""
    referenced: set[str] = set()
    for index, catalog in releases:
        referenced |= referenced_keys(index, catalog)
    # Unhashed `<stem>.json` is a duplicate only of the live `<stem>.<hash>.json`.
    live_by_stem = {k.rsplit(".", 2)[0]: k for k in referenced_keys(*releases[0]) if k.startswith("sites/")}
    plan = PrunePlan(referenced=len(referenced & objects.keys()))
    cutoff = now - timedelta(days=grace_days)
    for key, obj in sorted(objects.items()):
        plan.sizes[key] = int(obj["size"])
        if key in referenced or "/" not in key:
            continue
        if _PLAIN.fullmatch(key):
            twin = live_by_stem.get(key[: -len(".json")])
            if twin is not None and objects.get(twin, {}).get("etag") == obj["etag"]:
                plan.duplicates.append(key)
            else:
                plan.kept_unknown.append(key)
        elif _HASHED.fullmatch(key):
            modified = datetime.fromisoformat(str(obj["modified"]))
            if modified <= cutoff:
                plan.unreferenced.append(key)
            else:
                plan.retained[key] = (modified + timedelta(days=grace_days)).date().isoformat()
        else:
            plan.kept_unknown.append(key)
    return plan


def list_objects(client: Any, bucket: str) -> dict[str, dict[str, Any]]:
    objects: dict[str, dict[str, Any]] = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents") or []:
            objects[obj["Key"]] = {
                "etag": (obj.get("ETag") or "").strip('"').lower(),
                "size": obj.get("Size", 0),
                "modified": obj["LastModified"].isoformat(),
            }
    return objects


def _read(client: Any, bucket: str, key: str) -> bytes:
    return client.get_object(Bucket=bucket, Key=key)["Body"].read()


def _releases(client: Any, bucket: str, objects: dict[str, Any], backups: Path) -> list[tuple[dict, dict | None]]:
    """The live release first, then every locally backed-up release."""
    catalog = json.loads(_read(client, bucket, "catalog.json")) if "catalog.json" in objects else None
    releases = [(json.loads(_read(client, bucket, "index.json")), catalog)]
    for index_path in sorted(backups.glob("*/index.json")):
        catalog_path = index_path.parent / "catalog.json"
        releases.append((
            json.loads(index_path.read_bytes()),
            json.loads(catalog_path.read_bytes()) if catalog_path.is_file() else None,
        ))
    return releases


def prune_r2(
    client: Any,
    bucket: str,
    *,
    expected: str | None = None,
    grace_days: int = GRACE_DAYS,
    now: datetime | None = None,
    backups: Path | None = None,
    archive: Path | None = None,
) -> tuple[PrunePlan, dict[str, Any]]:
    """Plan, and with `expected` set to that plan's digest, archive then delete."""
    now = now or datetime.now(timezone.utc)
    backups = backups or PIPELINE_DIR / "cache" / "release-backups"
    objects = list_objects(client, bucket)
    if "index.json" not in objects:
        raise RuntimeError("Bucket has no index.json; refusing to plan a prune")
    index_etag = objects["index.json"]["etag"]
    releases = _releases(client, bucket, objects, backups)
    missing = referenced_keys(*releases[0]) - objects.keys()
    if missing:
        raise RuntimeError(f"Live release is missing {len(missing)} referenced object(s); fix that before pruning")
    plan = plan_prune(objects, releases, now=now, grace_days=grace_days)
    etags = {k: v["etag"] for k, v in objects.items()}
    summary = plan.summary(etags)
    if expected is None:
        return plan, summary
    if expected != summary["digest"]:
        raise RuntimeError("Deletion list differs from the approved dry run; run a new dry run")

    archive = archive or PIPELINE_DIR / "cache" / "r2-archive" / now.strftime("%Y%m%dT%H%M%SZ")
    for key in plan.unreferenced:
        payload = _read(client, bucket, key)
        if hashlib.md5(payload).hexdigest() != etags[key]:
            raise RuntimeError(f"Archive download did not match R2: {key}")
        target = archive / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        if target.read_bytes() != payload:
            raise RuntimeError(f"Failed to verify archived copy: {key}")
    if plan.unreferenced:
        (archive / "_manifest.json").write_text(
            json.dumps({k: objects[k] for k in plan.unreferenced}, indent=1), encoding="utf-8"
        )

    if list_objects(client, bucket).get("index.json", {}).get("etag") != index_etag:
        raise RuntimeError("Production index changed since planning; nothing was deleted")
    keys = plan.deletions
    for i in range(0, len(keys), 1000):
        resp = client.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in keys[i : i + 1000]]})
        errors = resp.get("Errors") or []
        if errors:
            raise RuntimeError(f"R2 delete failed for {len(errors)} key(s), e.g. {errors[0].get('Key')}")

    after = list_objects(client, bucket)
    lost = referenced_keys(*releases[0]) - after.keys()
    if lost:
        raise RuntimeError(f"{len(lost)} live object(s) are missing after pruning; restore them now")
    summary["deleted"] = len(keys)
    summary["archive"] = str(archive) if plan.unreferenced else None
    return plan, summary
