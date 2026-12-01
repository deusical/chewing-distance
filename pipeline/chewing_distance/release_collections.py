"""Collection membership checks for a complete public release."""

from __future__ import annotations

from collections import defaultdict


def _id(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def validate_release_collections(index: object, manifest: object) -> list[str]:
    """Return production collection errors; unpublished manifest IDs are allowed.

    Published sites must have exactly the memberships declared by the manifest.
    Legacy site aliases follow the same mapping used by the release builder.
    This is separate from general validation of local or partial builds.
    """
    if not isinstance(index, dict) or not isinstance(index.get("sites"), list):
        return ["Invalid index sites for collection validation"]
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0":
        return ["collections.json must use schema_version '1.0'"]
    collections = manifest.get("collections")
    if not isinstance(collections, list) or not collections:
        return ["collections.json must contain a nonempty collections list"]
    aliases = manifest.get("legacy_slug_map", {})
    if not isinstance(aliases, dict) or any(not _id(k) or not _id(v) for k, v in aliases.items()):
        return ["collections.json has an invalid legacy_slug_map"]

    errors: list[str] = []
    memberships: dict[str, set[str]] = defaultdict(set)
    collection_ids: set[str] = set()

    def members(entry: dict, label: str) -> set[str]:
        ids = entry.get("site_ids")
        if not isinstance(ids, list) or any(not _id(sid) for sid in ids):
            errors.append(f"{label}: site_ids must be a list of nonempty IDs")
            return set()
        canonical = {aliases.get(sid, sid) for sid in ids}
        if len(canonical) != len(ids):
            errors.append(f"{label}: duplicate site IDs (including aliases)")
        if type(entry.get("count")) is not int or entry["count"] != len(ids):
            errors.append(f"{label}: count does not match site_ids")
        return canonical

    for collection in collections:
        if not isinstance(collection, dict) or not _id(collection.get("id")):
            errors.append("collections.json contains an invalid collection ID")
            continue
        cid = collection["id"]
        if cid in collection_ids:
            errors.append(f"Duplicate collection ID: {cid}")
            continue
        collection_ids.add(cid)
        ids = members(collection, f"Collection {cid}")
        for sid in ids:
            memberships[sid].add(cid)

        slices = collection.get("slices", [])
        if not isinstance(slices, list):
            errors.append(f"Collection {cid}: slices must be a list")
            continue
        slice_ids: set[str] = set()
        for slice_ in slices:
            if not isinstance(slice_, dict) or not _id(slice_.get("id")):
                errors.append(f"Collection {cid}: invalid slice ID")
                continue
            slice_id = slice_["id"]
            label = f"Collection {cid}, slice {slice_id}"
            if slice_id in slice_ids:
                errors.append(f"{label}: duplicate slice ID")
                continue
            slice_ids.add(slice_id)
            if outside := members(slice_, label) - ids:
                errors.append(f"{label}: site IDs outside collection: {', '.join(sorted(outside)[:5])}")

    published: set[str] = set()
    for row in index["sites"]:
        if not isinstance(row, dict) or not _id(row.get("id")):
            errors.append("index.json contains an invalid site ID")
            continue
        sid = row["id"]
        canonical = aliases.get(sid, sid)
        if canonical in published:
            errors.append(f"Duplicate published site ID: {sid} (including aliases)")
        published.add(canonical)
        primary = row.get("collection")
        declared = row.get("collections")
        if declared is None:
            declared = [primary] if _id(primary) else []
        if not isinstance(declared, list) or not declared or any(not _id(cid) for cid in declared):
            errors.append(f"[{sid}] no valid declared collections")
            continue
        expected = set(declared)
        if len(expected) != len(declared):
            errors.append(f"[{sid}] duplicate declared collections")
        if primary is not None and (not _id(primary) or primary not in expected):
            errors.append(f"[{sid}] primary collection is not in declared collections")
        actual = memberships.get(canonical, set())
        if missing := expected - actual:
            errors.append(f"[{sid}] missing from declared collections: {', '.join(sorted(missing))}")
        if extra := actual - expected:
            errors.append(f"[{sid}] undeclared manifest collections: {', '.join(sorted(extra))}")
    return errors
