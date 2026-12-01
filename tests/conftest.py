"""Tests never depend on the private site manifests: the fallback registry is a small fixture."""

from pathlib import Path

import pytest

FIXTURE_MANIFESTS = Path(__file__).parent / "fixtures" / "manifests"


@pytest.fixture(autouse=True)
def _fixture_manifests(monkeypatch):
    from chewing_distance import merge_all, sites

    monkeypatch.setattr(sites, "DEFAULT_MANIFESTS_DIR", FIXTURE_MANIFESTS)
    monkeypatch.setattr(merge_all, "DEFAULT_MANIFESTS_DIR", FIXTURE_MANIFESTS)
