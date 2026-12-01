from __future__ import annotations

from copy import deepcopy

import pytest

from chewing_distance.release_collections import validate_release_collections


@pytest.fixture
def release():
    index = {"sites": [
        {"id": "a", "collection": "first", "collections": ["first", "second"]},
        {"id": "b", "collection": "first", "collections": ["first"]},
    ]}
    manifest = {"schema_version": "1.0", "legacy_slug_map": {"old_a": "a"}, "collections": [
        {"id": "first", "count": 3, "site_ids": ["old_a", "b", "unpublished"], "slices": [
            {"id": "subset", "count": 2, "site_ids": ["a", "unpublished"]},
        ]},
        {"id": "second", "count": 1, "site_ids": ["a"], "slices": []},
    ]}
    return index, manifest


def test_valid_multimembership_alias_and_unpublished_sites(release):
    index, manifest = release
    assert validate_release_collections(index, manifest) == []
    del index["sites"][1]["collections"]
    assert validate_release_collections(index, manifest) == []


def test_missing_membership_rejected(release):
    index, manifest = release
    manifest["collections"][1].update(site_ids=[], count=0)
    assert validate_release_collections(index, manifest) == ["[a] missing from declared collections: second"]


def test_undeclared_membership_rejected(release):
    index, manifest = release
    manifest["collections"][1].update(site_ids=["a", "b"], count=2)
    assert validate_release_collections(index, manifest) == ["[b] undeclared manifest collections: second"]


def test_duplicate_collection_and_canonical_members_rejected(release):
    index, manifest = release
    first = manifest["collections"][0]
    first["site_ids"].append("a")
    first["count"] += 1
    manifest["collections"].append(deepcopy(first))
    errors = validate_release_collections(index, manifest)
    assert any("duplicate site IDs" in error for error in errors)
    assert "Duplicate collection ID: first" in errors


def test_duplicate_and_inconsistent_index_declarations_rejected(release):
    index, manifest = release
    index["sites"][0]["collections"].append("second")
    index["sites"][1]["collection"] = "second"
    errors = validate_release_collections(index, manifest)
    assert "[a] duplicate declared collections" in errors
    assert "[b] primary collection is not in declared collections" in errors


def test_slice_membership_and_counts(release):
    index, manifest = release
    first = manifest["collections"][0]
    first["count"] = 2
    first["slices"][0]["site_ids"] = ["outside", "outside"]
    errors = validate_release_collections(index, manifest)
    assert "Collection first: count does not match site_ids" in errors
    assert any("duplicate site IDs" in error for error in errors)
    assert "Collection first, slice subset: site IDs outside collection: outside" in errors


@pytest.mark.parametrize("manifest", [{}, {"schema_version": "1.0", "collections": []}, None])
def test_missing_or_invalid_manifest_rejected(release, manifest):
    assert validate_release_collections(release[0], manifest)


def test_malformed_ids_rejected_without_crash(release):
    index, manifest = release
    manifest["collections"][0]["site_ids"] = [{}]
    index["sites"][0]["collections"] = [None]
    assert validate_release_collections(index, manifest)
