"""Sync editable source data (site manifests, research inventories, curated v2 bundles) with a private R2 bucket.

Source data lives at its usual paths in the checkout but is ignored by Git. Snapshots are immutable
`.tar.gz` objects; `latest.json` names the current one. Uses the maintainer's `wrangler login`.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = "pipeline/cache/source-data.json"
DEFAULT_BUCKET = "chewing-distance-source"
PATTERNS = (
    "pipeline/manifests/*.json",
    "pipeline/build_collections.py",
    "pipeline/build_top200_manifest.py",
    "pipeline/cache/v2_bundles/*.json",
    "pipeline/cache/v2_index.json",
    "research/targets/**/*.json",
)
EXCLUDED = frozenset({"pipeline/manifests/taxonomy.json"})  # source code, tracked in Git
REQUIRED = ("pipeline/manifests/collections.json", "pipeline/cache/v2_index.json")
MIN_V2_BUNDLES = 212


class SourceDataError(RuntimeError):
    pass


def _bucket() -> str:
    return os.environ.get("CD_SOURCE_BUCKET") or DEFAULT_BUCKET


def _wrangler(*args: str, missing_ok: bool = False) -> bool:
    exe = shutil.which("npx")
    if exe is None:
        raise SourceDataError("npx not found: install Node.js, then run `npx wrangler login`.")
    proc = subprocess.run(
        [exe, "--yes", "wrangler", *args, "--remote"], capture_output=True, text=True, encoding="utf-8"
    )
    if proc.returncode == 0:
        return True
    out = (proc.stdout or "") + (proc.stderr or "")
    if missing_ok and "specified key does not exist" in out.lower():
        return False
    raise SourceDataError(f"wrangler failed: {out.strip()[-800:]}")


def _get(key: str, dest: Path, *, missing_ok: bool = False) -> bool:
    return _wrangler("r2", "object", "get", f"{_bucket()}/{key}", "--file", str(dest), missing_ok=missing_ok)


def _put(key: str, src: Path) -> None:
    _wrangler("r2", "object", "put", f"{_bucket()}/{key}", "--file", str(src))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(root: Path = PROJECT_ROOT) -> dict[str, str]:
    """`relative path -> sha256` of every local source-data file."""
    files = {p.relative_to(root).as_posix() for pat in PATTERNS for p in root.glob(pat) if p.is_file()}
    return {rel: sha256(root / rel) for rel in sorted(files - EXCLUDED)}


def _base(root: Path) -> dict[str, Any]:
    path = root / STATE_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _write_state(root: Path, snap: dict[str, Any]) -> None:
    path = root / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, indent=1) + "\n", encoding="utf-8")


def _remote_latest(tmp: Path) -> dict[str, Any] | None:
    dest = tmp / "latest.json"
    return json.loads(dest.read_text(encoding="utf-8")) if _get("latest.json", dest, missing_ok=True) else None


def push(root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Upload a new snapshot. Refuses when the remote moved on since this checkout's last pull or push."""
    files = collect(root)
    missing = [r for r in REQUIRED if r not in files]
    if sum(r.startswith("pipeline/cache/v2_bundles/") for r in files) < MIN_V2_BUNDLES:
        missing.append("pipeline/cache/v2_bundles/")
    if missing:
        raise SourceDataError(f"Refusing to push incomplete source data; missing {', '.join(missing)}.")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        latest = _remote_latest(tmp)
        base = _base(root)
        if latest and latest["id"] != base.get("id"):
            raise SourceDataError(
                f"Remote is at {latest['id']} but this checkout is based on {base.get('id')}. "
                "Pull into another checkout, merge your changes there, then push."
            )
        if latest and latest["files"] == files:
            return latest
        archive = tmp / "snapshot.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for rel in files:
                tar.add(root / rel, arcname=rel)
        digest = sha256(archive)
        snap_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{digest[:12]}"
        snap = {
            "id": snap_id,
            "archive": f"snapshots/{snap_id}.tar.gz",
            "sha256": digest,
            "parent": (latest or {}).get("id"),
            "files": files,
        }
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps(snap, indent=1) + "\n", encoding="utf-8")
        _put(snap["archive"], archive)
        _put(f"snapshots/{snap_id}.json", manifest)
        _put("latest.json", manifest)
    _write_state(root, snap)
    return snap


def pull(root: Path = PROJECT_ROOT, *, snapshot: str | None = None, force: bool = False) -> dict[str, Any]:
    """Download, verify and install a snapshot. Refuses to overwrite unpushed local changes."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        if snapshot:
            dest = tmp / "manifest.json"
            _get(f"snapshots/{snapshot}.json", dest)
            snap = json.loads(dest.read_text(encoding="utf-8"))
        else:
            found = _remote_latest(tmp)
            if found is None:
                raise SourceDataError(f"No source data in bucket {_bucket()}.")
            snap = found
        local = collect(root)
        base_files = _base(root).get("files") or {}
        edited = [r for r, h in local.items() if h not in (snap["files"].get(r), base_files.get(r))]
        if edited and not force:
            raise SourceDataError(
                f"{len(edited)} local file(s) have unpushed changes (e.g. {edited[0]}). "
                "Push them, or use --force to overwrite."
            )
        archive = tmp / "snapshot.tar.gz"
        _get(snap["archive"], archive)
        if sha256(archive) != snap["sha256"]:
            raise SourceDataError("Downloaded archive does not match its checksum.")
        staged = tmp / "staged"
        with tarfile.open(archive) as tar:
            tar.extractall(staged, filter="data")
        bad = [r for r, h in snap["files"].items() if not (staged / r).is_file() or sha256(staged / r) != h]
        if bad:
            raise SourceDataError(f"{len(bad)} file(s) failed verification (e.g. {bad[0]}).")
        for rel in snap["files"]:
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(staged / rel, dest)
        # Files the snapshot dropped: remove only ones this checkout got from an earlier snapshot.
        for rel in set(local) - set(snap["files"]):
            if rel in base_files:
                (root / rel).unlink()
    _write_state(root, snap)
    return snap
