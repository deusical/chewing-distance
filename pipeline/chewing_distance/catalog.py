"""Light startup catalog plus per-collection curve files for a v3 split release.

`catalog.json` is `index.json` without the reachability curves, plus a map
from collection ID to the hash of `curves/<collection>.<hash>.json`. Each
site's curves live in the file for its primary `collection`, so no site is
stored twice. Joining the catalog with its curve files reproduces the index.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

FILENAME = "catalog.json"
CURVES_DIR = "curves"
CURVE_FIELDS: tuple[str, ...] = (
    "curve_border_broad_0_25",
    "curve_point_broad_0_25",
    "curve_border_strict_0_25",
    "curve_point_strict_0_25",
    "domain_curves_border",
    "domain_curves_point",
)
_COLLECTION_ID = re.compile(r"^[a-z0-9_]+$")


def dump(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def curves_key(collection: str, digest: str) -> str:
    return f"{CURVES_DIR}/{collection}.{digest}.json"


def split_index(index: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return the catalog and `{relative path: bytes}` for each curve file."""
    partitions: dict[str, dict[str, dict[str, Any]]] = {}
    rows: list[dict[str, Any]] = []
    for row in index["sites"]:
        collection = str(row.get("collection") or "")
        if not _COLLECTION_ID.match(collection):
            raise ValueError(f"[{row.get('id')}] invalid primary collection {collection!r}")
        curves = {field: row[field] for field in CURVE_FIELDS if field in row}
        partitions.setdefault(collection, {})[row["id"]] = curves
        rows.append({k: v for k, v in row.items() if k not in CURVE_FIELDS})

    files: dict[str, bytes] = {}
    hashes: dict[str, str] = {}
    for collection in sorted(partitions):
        payload = dump({
            "schema_version": index["schema_version"],
            "collection": collection,
            "sites": partitions[collection],
        })
        digest = hashlib.md5(payload).hexdigest()[:8]
        hashes[collection] = digest
        files[curves_key(collection, digest)] = payload

    catalog = {
        "schema_version": index["schema_version"],
        "count": index["count"],
        "walk_speed_mps": index["walk_speed_mps"],
        "curves": hashes,
        "sites": rows,
    }
    return catalog, files


def write_catalog(data_dir: Path | str) -> Path:
    """Write `catalog.json` and `curves/` from the release's `index.json`."""
    root = Path(data_dir)
    index = json.loads((root / "index.json").read_bytes())
    catalog, files = split_index(index)
    curves_dir = root / CURVES_DIR
    curves_dir.mkdir(exist_ok=True)
    for stale in curves_dir.glob("*.json"):
        if f"{CURVES_DIR}/{stale.name}" not in files:
            stale.unlink()
    for rel, payload in files.items():
        (root / rel).write_bytes(payload)
    target = root / FILENAME
    target.write_bytes(dump(catalog))
    return target


def validate_catalog(root: Path, catalog: Any, index: Mapping[str, Any]) -> list[str]:
    """The catalog and its curve files must join back into exactly the index."""
    if not isinstance(catalog, dict) or not isinstance(catalog.get("curves"), dict):
        return [f"{FILENAME}: missing curves map"]
    errors: list[str] = []
    curves: dict[str, dict[str, Any]] = {}
    for collection, digest in catalog["curves"].items():
        path = root / curves_key(str(collection), str(digest))
        try:
            raw = path.read_bytes()
        except OSError:
            errors.append(f"{FILENAME}: missing {path.name}")
            continue
        if hashlib.md5(raw).hexdigest()[:8] != digest:
            errors.append(f"{FILENAME}: {path.name} hash differs")
            continue
        part = json.loads(raw)
        if part.get("collection") != collection:
            errors.append(f"{FILENAME}: {path.name} has the wrong collection")
        for sid, site_curves in (part.get("sites") or {}).items():
            if sid in curves:
                errors.append(f"{FILENAME}: [{sid}] curves appear in two collections")
            curves[sid] = {"collection": collection, **site_curves}

    for key in ("schema_version", "count", "walk_speed_mps"):
        if catalog.get(key) != index.get(key):
            errors.append(f"{FILENAME}: {key} differs from index")
    rows = catalog.get("sites") or []
    if len(rows) != len(index["sites"]):
        return [*errors, f"{FILENAME}: site count differs from index"]
    for row, expected in zip(rows, index["sites"]):
        sid = expected.get("id")
        site_curves = curves.pop(str(sid), None)
        if site_curves is None or site_curves.pop("collection") != row.get("collection"):
            errors.append(f"{FILENAME}: [{sid}] curves missing from its collection file")
            continue
        if {**row, **site_curves} != expected:
            errors.append(f"{FILENAME}: [{sid}] catalog and curves differ from index")
    if curves:
        errors.append(f"{FILENAME}: curves for unknown site(s) {', '.join(sorted(curves)[:5])}")
    referenced = {curves_key(str(c), str(d)) for c, d in catalog["curves"].items()}
    unreferenced = sorted(
        f"{CURVES_DIR}/{p.name}" for p in (root / CURVES_DIR).glob("*.json")
        if f"{CURVES_DIR}/{p.name}" not in referenced
    )
    if unreferenced:
        errors.append(f"{FILENAME}: unreferenced curve file(s) {', '.join(unreferenced[:5])}")
    return errors
