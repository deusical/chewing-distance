"""Unit tests for incremental Cloudflare R2 publishing (`chewing_distance.r2_sync`)."""

from __future__ import annotations

import hashlib
import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from chewing_distance.cli import main as cli_main
from chewing_distance.r2_sync import (
    DEFAULT_R2_BUCKET,
    IMMUTABLE_SITE_CACHE_CONTROL,
    INDEX_CACHE_CONTROL,
    SITE_CACHE_CONTROL,
    _cache_control_for_key,
    load_env_file,
    sync_data_to_r2,
)


class _FakePaginator:
    def __init__(self, remote_objects: dict[str, bytes]) -> None:
        self._remote = remote_objects

    def paginate(self, Bucket: str) -> list[dict[str, Any]]:  # noqa: N803
        contents = [
            {
                "Key": key,
                "ETag": f'"{hashlib.md5(body).hexdigest()}"',
            }
            for key, body in sorted(self._remote.items())
        ]
        return [{"Contents": contents}]


class _FakeS3Client:
    def __init__(
        self,
        remote_objects: dict[str, bytes] | None = None,
        *,
        fail_put_keys: set[str] | None = None,
        delete_errors: list[dict[str, str]] | None = None,
    ) -> None:
        self.remote: dict[str, bytes] = dict(remote_objects or {})
        self.fail_put_keys = set(fail_put_keys or set())
        self.delete_errors = list(delete_errors or [])
        self.put_order: list[tuple[str, str, str]] = []
        self.deleted_batches: list[list[str]] = []
        self._lock = threading.Lock()

    def get_paginator(self, name: str) -> _FakePaginator:
        assert name == "list_objects_v2"
        return _FakePaginator(self.remote)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.remote[Key])}

    def put_object(
        self,
        *,
        Bucket: str,  # noqa: N803
        Key: str,  # noqa: N803
        Body: bytes,  # noqa: N803
        ContentType: str,  # noqa: N803
        CacheControl: str,  # noqa: N803
    ) -> dict[str, Any]:
        with self._lock:
            self.put_order.append((Key, ContentType, CacheControl))
            if Key in self.fail_put_keys:
                raise OSError(f"Simulated upload failure for {Key}")
            self.remote[Key] = Body
        return {"ETag": f'"{hashlib.md5(Body).hexdigest()}"'}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:  # noqa: N803
        keys = [item["Key"] for item in Delete["Objects"]]
        with self._lock:
            self.deleted_batches.append(keys)
            if self.delete_errors:
                return {"Deleted": [], "Errors": self.delete_errors}
            for k in keys:
                self.remote.pop(k, None)
        return {"Deleted": [{"Key": k} for k in keys]}


def _make_sample_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    sites_dir = data_dir / "sites"
    sites_dir.mkdir(parents=True)
    (data_dir / "index.json").write_text('{"sites": ["a", "b"]}', encoding="utf-8")
    (sites_dir / "a.json").write_text('{"id": "a"}', encoding="utf-8")
    (sites_dir / "b.json").write_text('{"id": "b"}', encoding="utf-8")
    return data_dir


def test_load_env_file_handles_quotes_and_preserves_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env.r2"
    env_file.write_text(
        "# comment\n"
        'R2_ACCESS_KEY_ID="key\'inner"\n'
        "R2_SECRET_ACCESS_KEY='''wrapped'''\n"
        "R2_BUCKET=test-bucket\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("R2_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("R2_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.setenv("R2_BUCKET", "already-set")

    load_env_file(env_file)

    assert Path(env_file).exists()
    import os

    assert os.environ["R2_ACCESS_KEY_ID"] == "key'inner"
    # Strips only one outer pair of matching quotes
    assert os.environ["R2_SECRET_ACCESS_KEY"] == "''wrapped''"
    assert os.environ["R2_BUCKET"] == "already-set"


def test_sync_skips_unchanged_and_uploads_sites_before_index(tmp_path: Path) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    unchanged_a = (data_dir / "sites" / "a.json").read_bytes()
    client = _FakeS3Client(remote_objects={"sites/a.json": unchanged_a})

    summary = sync_data_to_r2(data_dir, bucket="bkt", client=client, workers=4)

    assert summary.total_local == 3
    assert summary.uploaded == 2
    assert summary.skipped_unchanged == 1
    assert summary.deleted == 0
    assert [k for k, _, _ in client.put_order] == ["sites/b.json", "index.json"]
    assert client.put_order[0][1:] == ("application/json", SITE_CACHE_CONTROL)
    assert client.put_order[1][1:] == ("application/json", INDEX_CACHE_CONTROL)


def test_sync_aborts_before_index_if_site_upload_fails(tmp_path: Path) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    client = _FakeS3Client(fail_put_keys={"sites/b.json"})

    with pytest.raises(OSError, match="Simulated upload failure"):
        sync_data_to_r2(data_dir, bucket="bkt", client=client, workers=2)

    assert all(k != "index.json" for k, _, _ in client.put_order)


def test_sync_dry_run_force_and_delete_errors(tmp_path: Path) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    existing = {
        "index.json": (data_dir / "index.json").read_bytes(),
        "sites/a.json": (data_dir / "sites" / "a.json").read_bytes(),
        "sites/b.json": (data_dir / "sites" / "b.json").read_bytes(),
        "sites/old.json": b"{}",
    }

    dry_client = _FakeS3Client(remote_objects=existing)
    dry_summary = sync_data_to_r2(
        data_dir, bucket="bkt", client=dry_client, force=True, delete_stale=True, dry_run=True
    )
    assert dry_summary.uploaded == 3
    assert dry_summary.deleted == 1
    assert dry_client.put_order == []
    assert dry_client.deleted_batches == []

    err_client = _FakeS3Client(
        remote_objects=existing,
        delete_errors=[{"Key": "sites/old.json", "Code": "AccessDenied", "Message": "Denied"}],
    )
    with pytest.raises(RuntimeError, match="R2 delete_objects failed"):
        sync_data_to_r2(data_dir, bucket="bkt", client=err_client, delete_stale=True)


def test_cli_publish_missing_credentials_returns_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    monkeypatch.setattr("chewing_distance.r2_sync.load_env_file", lambda env_path=None: None)
    monkeypatch.delenv("R2_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("R2_SECRET_ACCESS_KEY", raising=False)

    rc = cli_main(["publish", "--data-dir", str(data_dir), "--bucket", "bkt", "--skip-validate"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "ERROR: Missing R2_ACCESS_KEY_ID or R2_SECRET_ACCESS_KEY" in err


def test_index_crlf_canonicalized_for_md5_and_upload(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    sites_dir = data_dir / "sites"
    sites_dir.mkdir(parents=True)

    lf_index = b'{\n  "schema_version": "2.1",\n  "sites": [\n    "msu"\n  ]\n}\n'
    crlf_index = lf_index.replace(b"\n", b"\r\n")
    site_bytes = b'{"id":"msu"}'

    (data_dir / "index.json").write_bytes(crlf_index)
    (sites_dir / "msu.json").write_bytes(site_bytes)

    # 1. Uploading from a CRLF Windows checkout sends canonical LF bytes and LF MD5 to R2
    upload_client = _FakeS3Client()
    upload_summary = sync_data_to_r2(data_dir, bucket="bkt", client=upload_client, workers=2)
    assert upload_summary.uploaded == 2
    assert upload_summary.skipped_unchanged == 0
    assert upload_client.remote["index.json"] == lf_index
    assert b"\r\n" not in upload_client.remote["index.json"]
    assert hashlib.md5(upload_client.remote["index.json"]).hexdigest() == hashlib.md5(lf_index).hexdigest()

    # 2. Existing CRLF index.json on disk matches Ubuntu LF ETag on R2 without false re-upload
    skip_client = _FakeS3Client(
        remote_objects={
            "index.json": lf_index,
            "sites/msu.json": site_bytes,
        }
    )
    skip_summary = sync_data_to_r2(data_dir, bucket="bkt", client=skip_client, workers=2)
    assert skip_summary.uploaded == 0
    assert skip_summary.skipped_unchanged == 2
    assert skip_client.put_order == []


def test_content_hashed_and_unhashed_site_cache_control(tmp_path: Path) -> None:
    assert IMMUTABLE_SITE_CACHE_CONTROL == "public, max-age=31536000, immutable"
    assert _cache_control_for_key("sites/msu.a1b2c3d4.json") == "public, max-age=31536000, immutable"
    assert _cache_control_for_key("sites/msu.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("index.json") == INDEX_CACHE_CONTROL
    assert _cache_control_for_key("collections.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("taxonomy.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("metrics_groups.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("metrics_types.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("sites/uc_berkeley/graph.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("sites/uc_berkeley/graph.11223344.json") == IMMUTABLE_SITE_CACHE_CONTROL
    assert _cache_control_for_key("sites/uc_berkeley/pois.food.json") == SITE_CACHE_CONTROL
    assert _cache_control_for_key("sites/uc_berkeley/pois.food.deadbeef.json") == IMMUTABLE_SITE_CACHE_CONTROL
    assert _cache_control_for_key("sites/uc_berkeley/pois.third_places.json") == SITE_CACHE_CONTROL
    assert (
        _cache_control_for_key("sites/uc_berkeley/pois.third_places.cafebabe.json")
        == IMMUTABLE_SITE_CACHE_CONTROL
    )

    data_dir = tmp_path / "data"
    sites_dir = data_dir / "sites"
    sites_dir.mkdir(parents=True)
    (data_dir / "index.json").write_bytes(b'{"sites":["msu"]}')
    (sites_dir / "msu.json").write_bytes(b'{"id":"msu"}')
    (sites_dir / "msu.a1b2c3d4.json").write_bytes(b'{"id":"msu"}')

    client = _FakeS3Client()
    summary = sync_data_to_r2(data_dir, bucket="bkt", client=client, workers=2)

    assert summary.total_local == 3
    assert summary.uploaded == 3
    assert client.put_order[-1][0] == "index.json"
    cache_by_key = {key: cc for key, _, cc in client.put_order}
    assert cache_by_key["sites/msu.a1b2c3d4.json"] == "public, max-age=31536000, immutable"
    assert cache_by_key["sites/msu.json"] == SITE_CACHE_CONTROL
    assert cache_by_key["index.json"] == INDEX_CACHE_CONTROL

    # Also verify automatic virtual hashed-key emission when index.json declares row["hash"]
    auto_dir = tmp_path / "auto_hashed"
    (auto_dir / "sites").mkdir(parents=True)
    (auto_dir / "index.json").write_text(
        '{"sites":[{"id":"drake","hash":"deadbeef"}]}\n', encoding="utf-8", newline="\n"
    )
    (auto_dir / "sites" / "drake.json").write_bytes(b'{"id":"drake"}')

    auto_client = _FakeS3Client()
    auto_summary = sync_data_to_r2(auto_dir, bucket="bkt", client=auto_client, workers=2)
    assert auto_summary.total_local == 3
    assert auto_summary.uploaded == 3
    assert auto_client.put_order[-1][0] == "index.json"
    auto_cc = {key: cc for key, _, cc in auto_client.put_order}
    assert auto_cc["sites/drake.json"] == SITE_CACHE_CONTROL
    assert auto_cc["sites/drake.deadbeef.json"] == "public, max-age=31536000, immutable"


def test_load_env_file_default_ignores_dotenv_and_loads_env_r2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    monkeypatch.setattr("chewing_distance.r2_sync.PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("R2_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("R2_BUCKET", raising=False)
    monkeypatch.delenv("UNRELATED_DOTENV_VAR", raising=False)

    (tmp_path / ".env").write_text(
        "R2_ACCESS_KEY_ID=wrong-from-dotenv\n"
        "R2_BUCKET=wrong-bucket-from-dotenv\n"
        "UNRELATED_DOTENV_VAR=leak\n",
        encoding="utf-8",
    )

    # Without .env.r2, .env must be ignored completely
    load_env_file()
    assert "R2_ACCESS_KEY_ID" not in os.environ
    assert "R2_BUCKET" not in os.environ
    assert "UNRELATED_DOTENV_VAR" not in os.environ

    # With .env.r2 present, only .env.r2 is loaded
    (tmp_path / ".env.r2").write_text(
        "R2_ACCESS_KEY_ID=from-env-r2\n",
        encoding="utf-8",
    )
    load_env_file()
    assert os.environ.get("R2_ACCESS_KEY_ID") == "from-env-r2"
    assert "R2_BUCKET" not in os.environ
    assert "UNRELATED_DOTENV_VAR" not in os.environ


def test_v3_split_bundle_virtual_hashes_crlf_metadata_and_stale_cleanup(tmp_path: Path) -> None:
    data_dir = tmp_path / "v3_data"
    cal_dir = data_dir / "sites" / "uc_berkeley"
    cal_dir.mkdir(parents=True)

    graph_bytes = b'{"id":"uc_berkeley","nodes":[],"edges":[]}'
    food_bytes = b'{"site_id":"uc_berkeley","domain":"food","count":1,"pois":[{"id":"p1"}]}'
    grocery_bytes = b'{"site_id":"uc_berkeley","domain":"grocery","count":1,"pois":[{"id":"g1"}]}'

    gh = hashlib.md5(graph_bytes).hexdigest()[:8]
    fh = hashlib.md5(food_bytes).hexdigest()[:8]
    grh = hashlib.md5(grocery_bytes).hexdigest()[:8]

    (cal_dir / "graph.json").write_bytes(graph_bytes)
    (cal_dir / "pois.food.json").write_bytes(food_bytes)
    (cal_dir / "pois.grocery.json").write_bytes(grocery_bytes)

    lf_collections = b'{\n  "schema_version": "1.0"\n}\n'
    lf_taxonomy = b'{\n  "schema_version": "1.0"\n}\n'
    lf_mg = b'{\n  "schema_version": "3.1",\n  "counting": "primary_type",\n  "groups": {}\n}\n'
    lf_mt = b'{\n  "schema_version": "3.1",\n  "counting": "primary_type",\n  "types": {}\n}\n'

    # Write top-level metadata with Windows CRLF to test canonical LF normalization
    (data_dir / "collections.json").write_bytes(lf_collections.replace(b"\n", b"\r\n"))
    (data_dir / "taxonomy.json").write_bytes(lf_taxonomy.replace(b"\n", b"\r\n"))
    (data_dir / "metrics_groups.json").write_bytes(lf_mg.replace(b"\n", b"\r\n"))
    (data_dir / "metrics_types.json").write_bytes(lf_mt.replace(b"\n", b"\r\n"))

    idx_obj = {
        "schema_version": "3.0",
        "sites": [
            {
                "id": "uc_berkeley",
                "graph_hash": gh,
                "poi_hashes": {"food": fh, "grocery": grh},
            }
        ],
    }
    (data_dir / "index.json").write_bytes(
        (json.dumps(idx_obj, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8")
    )

    stale_remote = {
        "sites/legacy_v2.json": b'{"id":"legacy_v2"}',
        "sites/legacy_v2.deadbeef.json": b'{"id":"legacy_v2"}',
        "sites/uc_berkeley/pois.transit.00112233.json": b"{}",
        # Unhashed copies are no longer published, so they are stale too.
        "sites/uc_berkeley/graph.json": graph_bytes,
        "unrelated/keep_me.txt": b"keep",
    }
    client = _FakeS3Client(remote_objects=stale_remote)
    summary = sync_data_to_r2(data_dir, bucket="bkt", client=client, workers=4, delete_stale=True)

    # 4 top-level meta + 3 hashed split bundles + 1 index.json = 8 total_local
    assert summary.total_local == 8
    assert summary.uploaded == 8
    assert summary.skipped_unchanged == 0
    assert summary.deleted == 4

    # index.json MUST be uploaded strictly last, after metadata and all split bundles
    uploaded_keys = [k for k, _, _ in client.put_order]
    assert uploaded_keys[-1] == "index.json"
    pre_index_uploaded = set(uploaded_keys[:-1])
    assert pre_index_uploaded == {
        "collections.json",
        "taxonomy.json",
        "metrics_groups.json",
        "metrics_types.json",
        f"sites/uc_berkeley/graph.{gh}.json",
        f"sites/uc_berkeley/pois.food.{fh}.json",
        f"sites/uc_berkeley/pois.grocery.{grh}.json",
    }

    cc_by_key = {k: cc for k, _, cc in client.put_order}
    assert cc_by_key["collections.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["taxonomy.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["metrics_groups.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["metrics_types.json"] == SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/graph.{gh}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/pois.food.{fh}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/pois.grocery.{grh}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key["index.json"] == INDEX_CACHE_CONTROL

    # Verify CRLF was stripped on R2 for all top-level metadata files
    for meta_key, expected_lf in (
        ("collections.json", lf_collections),
        ("taxonomy.json", lf_taxonomy),
        ("metrics_groups.json", lf_mg),
        ("metrics_types.json", lf_mt),
    ):
        assert client.remote[meta_key] == expected_lf
        assert b"\r\n" not in client.remote[meta_key]

    # Verify stale v2 & v3 keys were deleted while non-managed prefix survived
    assert "sites/legacy_v2.json" not in client.remote
    assert "sites/legacy_v2.deadbeef.json" not in client.remote
    assert "sites/uc_berkeley/pois.transit.00112233.json" not in client.remote
    assert "sites/uc_berkeley/graph.json" not in client.remote
    assert client.remote["unrelated/keep_me.txt"] == b"keep"

    # Re-running against the already-synced LF remote skips all 8 files
    client.put_order.clear()
    resync = sync_data_to_r2(data_dir, bucket="bkt", client=client, workers=2)
    assert resync.uploaded == 0
    assert resync.skipped_unchanged == 8
    assert client.put_order == []


def test_sync_refuses_incomplete_slim_fixture_checkout(tmp_path: Path) -> None:
    slim_dir = tmp_path / "slim_checkout"
    sites_dir = slim_dir / "sites"
    sites_dir.mkdir(parents=True)

    # Simulate a 212-campus index.json with only the 3 git fixture bundles present locally
    all_rows = [{"id": "uc_berkeley"}, {"id": "uop"}, {"id": "mills_hs"}] + [
        {"id": f"campus_{i}"} for i in range(209)
    ]
    (slim_dir / "index.json").write_text(json.dumps({"sites": all_rows}), encoding="utf-8")
    for fid in ("uc_berkeley", "uop", "mills_hs"):
        (sites_dir / f"{fid}.json").write_bytes(f'{{"id":"{fid}"}}'.encode("utf-8"))

    client = _FakeS3Client()
    with pytest.raises(RuntimeError, match="incomplete subset"):
        sync_data_to_r2(slim_dir, bucket="bkt", client=client, delete_stale=True)

    assert client.put_order == []
    assert client.deleted_batches == []

    # Explicit allow_partial=True overrides the guard when intentionally testing partial uploads
    partial_summary = sync_data_to_r2(slim_dir, bucket="bkt", client=client, allow_partial=True)
    assert partial_summary.uploaded == 4


def test_production_publish_preserves_baseline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    monkeypatch.setattr("chewing_distance.r2_sync.PIPELINE_DIR", tmp_path)
    monkeypatch.setattr("chewing_distance.validate.validate_data_dir", lambda path: SimpleNamespace(ok=True))
    candidate = json.dumps({"count": 2, "sites": [{"id": "a"}, {"id": "b"}]}).encode()
    (data_dir / "index.json").write_bytes(candidate)
    previous = json.dumps({"count": 2, "sites": [{"id": "a"}, {"id": "c"}]}).encode()
    client = _FakeS3Client({"index.json": previous, "collections.json": b"{}", "sites/c.oldhash.json": b"{}"})
    with pytest.raises(RuntimeError, match="Refusing to drop 1 published site"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client)
    assert not client.put_order
    assert not list(tmp_path.glob("cache/release-backups/*"))
    previous = json.dumps({"count": 1, "sites": [{"id": "a"}]}).encode()
    client.remote["index.json"] = previous
    dry = sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert dry.dry_run and not client.put_order
    assert not list(tmp_path.glob("cache/release-backups/*"))
    with pytest.raises(RuntimeError, match="approved dry-run digest"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, expected_release="wrong")
    assert not client.put_order
    sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, expected_release=dry.release_digest)
    backup, = list(tmp_path.glob("cache/release-backups/*"))
    assert (backup / "index.json").read_bytes() == previous
    assert (backup / "collections.json").read_bytes() == b"{}"
    assert client.put_order[-1][0] == "index.json"
    assert client.remote["index.json"] == candidate
    assert "sites/c.oldhash.json" in client.remote
    assert not client.deleted_batches


def test_production_publish_cannot_bypass_validation_or_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    client = _FakeS3Client()
    monkeypatch.setattr("chewing_distance.validate.validate_data_dir", lambda path: SimpleNamespace(ok=False, errors=["invalid bundle"]))
    with pytest.raises(RuntimeError, match="Production validation failed"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client)
    with pytest.raises(RuntimeError, match="retain prior objects"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, delete_stale=True)
    with pytest.raises(RuntimeError, match="retain prior objects"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, allow_partial=True)
    assert not client.put_order
    assert cli_main(["publish", "--bucket", DEFAULT_R2_BUCKET, "--skip-validate"]) == 1
    assert cli_main(["update", "--manifest", str(tmp_path / "missing.json"), "--publish"]) == 1


def test_production_rejects_conflicting_alias_and_stages_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    monkeypatch.setattr("chewing_distance.r2_sync.PIPELINE_DIR", tmp_path)
    monkeypatch.setattr("chewing_distance.validate.validate_data_dir", lambda path: SimpleNamespace(ok=True))
    body = (data_dir / "sites/a.json").read_bytes()
    digest = hashlib.md5(body).hexdigest()[:8]
    candidate = json.dumps({"count": 2, "sites": [{"id": "a", "hash": digest}, {"id": "b"}]}).encode()
    (data_dir / "index.json").write_bytes(candidate)
    (data_dir / "collections.json").write_bytes(b'{"new":true}')
    alias = data_dir / f"sites/a.{digest}.json"
    alias.write_bytes(b"wrong")
    previous = json.dumps({"count": 1, "sites": [{"id": "a"}]}).encode()
    client = _FakeS3Client({"index.json": previous, "collections.json": b"{}"})
    with pytest.raises(RuntimeError, match="Conflicting hashed release bundle"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert not client.put_order
    alias.write_bytes(body)
    dry = sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    client.fail_put_keys.add("sites/b.json")
    with pytest.raises(OSError, match="Simulated upload failure"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, expected_release=dry.release_digest)
    assert client.remote["collections.json"] == b"{}"
    assert client.remote["index.json"] == previous


def test_production_checks_collection_membership(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = _make_sample_data_dir(tmp_path)
    monkeypatch.setattr("chewing_distance.validate.validate_data_dir", lambda path: SimpleNamespace(ok=True))
    candidate = {"schema_version": "3.0", "count": 2, "sites": [
        {"id": "a", "collection": "first"}, {"id": "b", "collection": "first"},
    ]}
    (data_dir / "index.json").write_text(json.dumps(candidate), encoding="utf-8")
    (data_dir / "collections.json").write_text(json.dumps({
        "schema_version": "1.0", "collections": [{"id": "first", "count": 1, "site_ids": ["a"]}],
    }), encoding="utf-8")
    client = _FakeS3Client()
    with pytest.raises(RuntimeError, match="Production collection validation failed"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert not client.put_order


def test_production_arrivals_release_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from chewing_distance.arrivals import FILENAME, write_arrivals
    from test_type_metrics import _build_berkeley

    data_dir = _build_berkeley(tmp_path)
    monkeypatch.setattr("chewing_distance.r2_sync.PIPELINE_DIR", tmp_path)
    index_path = data_dir / "index.json"
    previous_index = index_path.read_bytes()
    client = _FakeS3Client({"index.json": previous_index})
    initial = sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)

    path = write_arrivals(data_dir, site_ids=[])
    with pytest.raises(RuntimeError, match="arrival metrics missing 1 site"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert not client.put_order

    write_arrivals(data_dir)
    approved = sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert approved.release_digest != initial.release_digest
    assert not client.put_order
    with pytest.raises(RuntimeError, match="approved dry-run digest"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, expected_release=initial.release_digest)
    assert not client.put_order

    # Force an index write so the metadata/index ordering is observable.
    sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, force=True, expected_release=approved.release_digest)
    keys = [key for key, _, _ in client.put_order]
    assert keys[-1] == "index.json"
    assert keys.index(FILENAME) > max(i for i, key in enumerate(keys) if key.startswith("sites/"))
    assert client.remote[FILENAME] == path.read_bytes()
    assert dict((key, cache) for key, _, cache in client.put_order)[FILENAME] == SITE_CACHE_CONTROL

    previous_arrivals = path.read_bytes()
    client.put_order.clear()
    path.unlink()
    with pytest.raises(RuntimeError, match="already includes arrival metrics"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert not client.put_order
    path.write_bytes(previous_arrivals)
    # Force a second publication to verify the previous sidecar is backed up.
    sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, force=True, expected_release=approved.release_digest)
    backups = list(tmp_path.glob(f"cache/release-backups/*/{FILENAME}"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == previous_arrivals


def test_production_v3_publishes_hashed_keys_and_rejects_conflicting_copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    site = data_dir / "sites" / "a"
    site.mkdir(parents=True)
    graph, food = b'{"graph":1}', b'{"food":1}'
    gh, fh = hashlib.md5(graph).hexdigest()[:8], hashlib.md5(food).hexdigest()[:8]
    (site / "graph.json").write_bytes(graph)
    (site / "pois.food.json").write_bytes(food)
    index = {"schema_version": "2.1", "count": 1, "sites": [{"id": "a", "graph_hash": gh, "poi_hashes": {"food": fh}}]}
    (data_dir / "index.json").write_text(json.dumps(index), encoding="utf-8")
    monkeypatch.setattr("chewing_distance.r2_sync.PIPELINE_DIR", tmp_path)
    monkeypatch.setattr("chewing_distance.validate.validate_data_dir", lambda path: SimpleNamespace(ok=True))
    client = _FakeS3Client({"index.json": json.dumps(index).encode()})

    dry = sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
    assert dry.total_local == 3 and dry.uploaded == 2  # the hashed graph and food files only

    (site / f"graph.{gh}.json").write_bytes(b'{"graph":"stale"}')
    with pytest.raises(RuntimeError, match="Conflicting hashed release bundle"):
        sync_data_to_r2(data_dir, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
