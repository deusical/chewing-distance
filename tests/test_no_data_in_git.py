"""Data never goes in Git. Force-added files bypass .gitignore, so CI checks tracked files too."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = re.compile(
    r"^(pipeline/(manifests/(?!taxonomy\.json$)|cache/|data_out|batches_|build_(collections|top200_manifest)\.py)"
    r"|research/(targets|state)/|web/public/data/|(.*/)?.wrangler/|(.*/)?.env(?!.example$|.production$)|web/src/data/(?!taxonomy\.json$))"
)
DATA_SUFFIXES = {".json", ".geojson", ".csv", ".parquet", ".gz", ".zip", ".sqlite", ".db", ".duckdb", ".pmtiles", ".png", ".jpg"}
MAX_DATA_BYTES = 16_000
MAX_BYTES = 150_000
LARGE_OK = {
    "pipeline/manifests/taxonomy.json",
    "web/src/data/taxonomy.json",
    "web/package-lock.json",
}
COORDINATE = re.compile(r"-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}")
MAX_COORDINATES = 60


def problems(name: str, body: bytes) -> list[str]:
    if FORBIDDEN.match(name):
        return [f"{name}: data path"]
    if name in LARGE_OK:
        return []
    out = []
    limit = MAX_DATA_BYTES if Path(name).suffix.lower() in DATA_SUFFIXES else MAX_BYTES
    if len(body) > limit:
        out.append(f"{name}: {len(body)} bytes exceeds {limit}")
    found = len(COORDINATE.findall(body.decode("utf-8", "replace")))
    if found > MAX_COORDINATES:
        out.append(f"{name}: {found} coordinate pairs")
    return out


def test_no_datasets_are_tracked() -> None:
    proc = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True)
    if proc.returncode != 0:
        pytest.skip("not a Git checkout")
    found = []
    for name in filter(None, proc.stdout.decode("utf-8").split("\0")):
        path = ROOT / name
        if path.is_file():
            found += problems(name, path.read_bytes())
    assert not found, "Datasets belong in R2, not Git:\n" + "\n".join(found)


def test_detects_data() -> None:
    assert problems("pipeline/manifests/sites_manifest_x.json", b"[]")
    assert problems("research/targets/x/inventory.json", b"[]")
    assert problems("web/src/sites.ts", b"37.87190, -122.25850\n" * 100)
    assert problems(".wrangler/cache/wrangler-account.json", b"{}")
    assert problems(".env.r2", b"")
    assert not problems(".env.example", b"")
    assert problems("x.json", b" " * 20_000)
    assert not problems("pipeline/manifests/taxonomy.json", b"{}")
