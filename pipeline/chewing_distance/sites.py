"""Site registry: which sites exist, which collection owns them, and how each is built.

Every site row lives in a manifest file listed by a collection in `collections.json`.
A site's *kind* decides how its walk origins are derived:

* `site`         – explicit data: `footprint` parts (OSM refs or GeoJSON) and named `points`.
                   Works for any kind of place, anywhere OSM has admin boundaries.
* `university`, `liberal_arts`, `high_school`
                 – the school heuristics, which derive the same data from OSM automatically.

Resolution order for a row's kind: an explicit `kind` field, then `site` when the row has a
`footprint`, then the kind of the row's `collection`, then the kind of the collection that
owns the manifest file the row came from.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_MANIFESTS_DIR = PACKAGE_DIR.parent / "manifests"

KIND_SITE = "site"
KIND_UNIVERSITY = "university"
KIND_LIBERAL_ARTS = "liberal_arts"
KIND_HIGH_SCHOOL = "high_school"
KINDS = frozenset({KIND_SITE, KIND_UNIVERSITY, KIND_LIBERAL_ARTS, KIND_HIGH_SCHOOL})

# Internal build shard per kind (stable: part of the graph cache key).
SHARD_BY_KIND = {
    KIND_UNIVERSITY: "univ",
    KIND_LIBERAL_ARTS: "lac50",
    KIND_HIGH_SCHOOL: "hs_bay",
    KIND_SITE: "site",
}


def load_collections(manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR) -> dict[str, Any]:
    path = Path(manifests_dir) / "collections.json"
    if not path.is_file():
        path = DEFAULT_MANIFESTS_DIR / "collections.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"No site manifests at {path}. Maintainers: run `chewing-distance data pull`. "
            "Otherwise write your own collections.json and manifests (see docs/DATA.md)."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def collection_kinds(collections: dict[str, Any]) -> dict[str, str]:
    """`collection id -> kind` (collections without a kind are schools of the university kind)."""
    return {str(c["id"]): str(c.get("kind") or KIND_UNIVERSITY) for c in collections.get("collections") or []}


def manifest_file_kinds(collections: dict[str, Any]) -> dict[str, str]:
    """`manifest file name -> kind of the first collection that lists it`, in collection order."""
    out: dict[str, str] = {}
    for c in collections.get("collections") or []:
        for name in c.get("manifest_files") or []:
            out.setdefault(str(name), str(c.get("kind") or KIND_UNIVERSITY))
    return out


def site_kind(row: dict[str, Any], *, default_kind: str, kinds_by_collection: dict[str, str]) -> str:
    explicit = row.get("kind")
    if explicit:
        if explicit not in KINDS:
            raise ValueError(f"[{row.get('id')}] unknown kind {explicit!r} (expected one of {sorted(KINDS)})")
        return str(explicit)
    if row.get("footprint"):
        return KIND_SITE
    col = row.get("collection")
    if col and str(col) in kinds_by_collection:
        return kinds_by_collection[str(col)]
    return default_kind


def load_site_registry(
    manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR,
    manifest_path: Path | str | None = None,
) -> dict[str, tuple[str, dict[str, Any]]]:
    """
    `site id -> (kind, manifest row)` for every site in every collection's manifest files
    (or only in `manifest_path`). Later files override earlier ones, in collection order.
    """
    collections = load_collections(manifests_dir)
    by_collection = collection_kinds(collections)
    file_kinds = manifest_file_kinds(collections)

    if manifest_path is not None:
        files = [Path(manifest_path)]
    else:
        files = [Path(manifests_dir) / name for name in file_kinds]

    registry: dict[str, tuple[str, dict[str, Any]]] = {}
    for path in files:
        if not path.is_file():
            continue
        default_kind = file_kinds.get(path.name, KIND_UNIVERSITY)
        for row in json.loads(path.read_text(encoding="utf-8")):
            kind = site_kind(row, default_kind=default_kind, kinds_by_collection=by_collection)
            registry[str(row["id"])] = (kind, dict(row))
    return registry


def kinds_for_manifest(manifest_path: Path | str, manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR) -> dict[str, str]:
    """`site id -> kind` for the rows of one manifest file."""
    return {sid: kind for sid, (kind, _) in load_site_registry(manifests_dir, manifest_path).items()}
