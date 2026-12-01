"""Coverage plugin: turn selection, discover merging, complete checks and manifest writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from shapely.geometry import Point, box

from chewing_distance.coverage import adapter, target, turns
from chewing_distance.coverage.target import DONE, EXCLUDED, NEEDS_REVIEW, REVISIT_S, TODO, Target, next_turn

LAT, LON = 37.40, -122.00
AREA = box(LON - 0.003, LAT - 0.002, LON + 0.003, LAT + 0.002)
GEOMS = {
    "way/1": AREA,
    "node/2": Point(LON + 0.001, LAT),
    "way/9": box(LON + 0.2, LAT, LON + 0.201, LAT + 0.001),  # 17 km away
    "node/3": Point(LON, LAT + 0.0005),
}


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    (manifests / "collections.json").write_text(json.dumps({"collections": []}), encoding="utf-8")
    monkeypatch.setattr(target, "MANIFESTS_DIR", manifests)
    monkeypatch.setattr(turns, "MANIFESTS_DIR", manifests)
    monkeypatch.setattr(turns, "COLLECTIONS_PATH", manifests / "collections.json")
    monkeypatch.setattr(turns, "load_site_registry", lambda d: {})
    monkeypatch.setattr(
        turns, "resolve_osm_geometries", lambda refs, missing_ok=False: {r: GEOMS[r] for r in refs if r in GEOMS}
    )
    monkeypatch.setattr(turns, "nearby_candidates", lambda lat, lon, scope: [])
    monkeypatch.setattr(turns, "site_scope", lambda s: [])
    monkeypatch.setattr(turns, "overture_buildings", lambda lat, lon: [])
    targets = tmp_path / "targets"
    folder = targets / "t"
    folder.mkdir(parents=True)
    spec = {
        "id": "t",
        "title": "Test sites",
        "mode": "open",
        "definition": "Test.",
        "collection": {"id": "test_sites", "display": {"title": "Test Sites"}},
    }
    (folder / "target.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(adapter, "TARGETS_DIR", targets)
    monkeypatch.setattr(adapter, "load_targets", lambda: target.load_targets(targets))
    monkeypatch.setattr(adapter, "CORRECTIONS_PATH", tmp_path / "corrections.json")
    return tmp_path, manifests, folder


def _finish(context: dict, reply: dict, cycle: str = "c1") -> dict:
    text = "Here you go.\n```json\n" + json.dumps(reply) + "\n```\nSIMPLE_AGENT_STATUS: NEXT"
    return adapter.handle({"operation": "finish", "cycleId": cycle, "context": context, "response": text})


def test_turn_order_completes_before_discovering_and_saturates(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    assert next_turn([t], 1000)[0] == "discover"
    t.sites["a"] = {"id": "a", "name": "A", "status": TODO}
    kind, _, ids, _ = next_turn([t], 1000)
    assert (kind, ids) == ("complete", ["a"])
    t.sites["a"]["status"] = DONE
    t.rounds = [{"at": 900, "new": 5}]
    assert next_turn([t], 1000)[0] == "discover"  # the last round still found something
    t.rounds.append({"at": 1000, "new": 0})
    kind, _, _, wait = next_turn([t], 1000)
    assert kind == "idle" and wait == min(86400, REVISIT_S)
    assert next_turn([t], 1000 + REVISIT_S)[0] == "discover"


def test_targets_take_turns(env) -> None:
    _, _, folder = env
    a, b = Target.load(folder), Target.load(folder)
    a.spec = {**a.spec, "id": "a"}
    b.spec = {**b.spec, "id": "b"}
    a.sites["x"] = {"id": "x", "name": "X", "status": TODO, "updated_at": 500}
    assert next_turn([a, b], 1000)[1].id == "b"  # b never had a turn
    b.rounds = [{"at": 900, "new": 3}]
    assert next_turn([a, b], 1000)[1].id == "a"


def test_prepare_can_focus_one_target(env, monkeypatch) -> None:
    _, _, folder = env
    a, b = Target.load(folder), Target.load(folder)
    b.spec = {**b.spec, "id": "b"}
    monkeypatch.setattr(adapter, "load_targets", lambda: [a, b])
    result = adapter.handle({"operation": "prepare", "targetId": "b"})
    assert result["context"]["target"] == "b"
    assert result["context"]["turn"] == "discover"
    assert adapter.handle({"operation": "prepare", "targetId": "missing"})["status"] == "pause"


def test_needs_review_waits_for_a_person(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    t.rounds = [{"at": 0, "new": 0}]
    t.sites["a"] = {"id": "a", "name": "A", "status": NEEDS_REVIEW, "updated_at": 0}
    assert next_turn([t], 10)[0] == "idle"
    assert next_turn([t], 10 * REVISIT_S)[0] == "discover"  # only the target is revisited


def test_a_later_round_can_overrule_an_exclusion(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    t.sites["delta_lab"] = {"id": "delta_lab", "name": "Delta Lab", "status": EXCLUDED, "reason": "no staff count"}
    t.save()
    reply = {"approach": "recheck", "sites": [{"name": "Delta Lab", "lat": LAT, "lon": LON, "sources": ["https://d"]}]}
    out = _finish({"turn": "discover", "target": "t", "sites": []}, reply)
    assert "1 new" in out["summary"]
    site = Target.load(folder).sites["delta_lab"]
    assert site["status"] == TODO and site["sources"] == ["https://d"]


def test_discover_merges_new_sites_and_dedupes(env) -> None:
    _, _, folder = env
    reply = {
        "approach": "lists",
        "sites": [
            {"name": "Alpha Campus", "city": "X", "lat": LAT, "lon": LON, "osm": "way/1", "sources": ["https://a"]},
            {"name": "Beta HQ", "osm": "way/404"},  # unknown element: kept without it
            {"name": "Gamma", "lat": LAT, "lon": LON, "osm": "way/9"},  # element far away: dropped
            {"name": "alpha campus"},  # duplicate by name
        ],
        "ruled_out": [{"name": "Delta Lab", "reason": "biotech"}],
    }
    out = _finish({"turn": "discover", "target": "t", "sites": []}, reply)
    assert out["status"] == "complete" and "3 new of 4" in out["summary"]
    t = Target.load(folder)
    assert t.sites["alpha_campus"]["osm"] == "way/1"
    assert t.sites["beta_hq"]["osm"] is None
    assert t.sites["gamma"]["osm"] is None
    assert t.sites["delta_lab"]["status"] == EXCLUDED
    # A retried finish of the same cycle changes nothing.
    again = _finish({"turn": "discover", "target": "t", "sites": []}, reply)
    assert again["summary"] == out["summary"] and len(Target.load(folder).rounds) == 1


def test_complete_corrects_once_then_writes_manifest(env) -> None:
    _, manifests, folder = env
    t = Target.load(folder)
    t.sites["alpha"] = {"id": "alpha", "name": "Alpha", "status": TODO, "lat": LAT, "lon": LON, "city": "X"}
    t.sites["beta"] = {"id": "beta", "name": "Beta", "status": TODO, "lat": LAT, "lon": LON}
    t.save()
    ctx = {"turn": "complete", "target": "t", "sites": ["alpha", "beta"]}
    good = {"id": "alpha", "status": "done", "short_name": "Alpha", "footprint": ["way/1"],
            "points": [{"label": "Main", "osm": "node/2", "main": True}, {"label": "Gate", "lat": LAT, "lon": LON}],
            "attributes": {"employees": {"value": 5000, "source": "https://x"}, "junk": {"value": 1}}}
    bad = {"id": "beta", "status": "done", "footprint": ["node/3", "way/404"], "points": [{"label": "P", "osm": "node/3"}]}

    first = _finish(ctx, {"sites": [good, bad]})
    assert first["status"] == "correct" and "node/3 is not an area" in first["prompt"] and "way/404" in first["prompt"]
    assert not (manifests / "sites_manifest_test_sites.json").exists()

    second = _finish(ctx, {"sites": [good, bad]})
    assert second["status"] == "complete" and "1 done, 1 needs_review" in second["summary"]
    t = Target.load(folder)
    assert t.sites["beta"]["status"] == NEEDS_REVIEW and "automatic checks" in t.sites["beta"]["reason"]
    rows = json.loads((manifests / "sites_manifest_test_sites.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in rows] == ["alpha"]
    row = rows[0]
    assert row["footprint"] == ["way/1"] and row["points"][0] == {"label": "Main", "osm": "node/2", "main": True}
    assert row["attributes"] == {"employees": 5000} and row["collection"] == "test_sites"
    cols = json.loads((manifests / "collections.json").read_text(encoding="utf-8"))["collections"]
    assert cols[0]["id"] == "test_sites" and cols[0]["site_ids"] == ["alpha"] and cols[0]["kind"] == "site"


def test_unparseable_reply_corrects_then_pauses(env) -> None:
    ctx = {"turn": "discover", "target": "t", "sites": []}
    req = {"operation": "finish", "cycleId": "c9", "context": ctx, "response": "no json here"}
    assert adapter.handle(req)["status"] == "correct"
    assert adapter.handle(req)["status"] == "pause"


def test_parse_reply_takes_the_last_json_block() -> None:
    text = 'x ```json\n{"a": 1}\n``` y ```json\n{"b": 2}\n```'
    assert turns.parse_reply(text) == {"b": 2}
    assert turns.parse_reply('prefix {"c": 3} suffix') == {"c": 3}


def test_unlocated_site_gets_its_location_and_one_more_turn(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    t.sites["gamma"] = {"id": "gamma", "name": "Gamma", "status": TODO, "lat": None, "lon": None}
    t.sites["delta"] = {"id": "delta", "name": "Delta", "status": TODO, "lat": LAT, "lon": LON}
    t.save()
    ctx = {"turn": "complete", "target": "t", "sites": ["gamma", "delta"]}
    unsure = {"status": "needs_review", "reason": "no OSM polygon", "points": [{"label": "HQ", "lat": LAT, "lon": LON}]}
    out = _finish(ctx, {"sites": [{"id": "gamma", **unsure}, {"id": "delta", **unsure}]})
    assert out["status"] == "complete"
    t = Target.load(folder)
    assert t.sites["gamma"]["status"] == TODO and t.sites["gamma"]["lat"] == pytest.approx(LAT)
    assert t.sites["gamma"]["reason"].startswith("moved to where")
    assert t.sites["delta"]["status"] == NEEDS_REVIEW  # placed where it already was


def test_mislocated_site_moves_once(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    t.sites["eps"] = {"id": "eps", "name": "Eps", "status": TODO, "lat": LAT + 0.01, "lon": LON}  # ~1.1 km off
    t.save()
    ctx = {"turn": "complete", "target": "t", "sites": ["eps"]}
    unsure = {"id": "eps", "status": "needs_review", "reason": "wrong area", "points": [{"label": "HQ", "lat": LAT, "lon": LON}]}
    _finish(ctx, {"sites": [unsure]}, "c1")
    s = Target.load(folder).sites["eps"]
    assert s["status"] == TODO and s["lat"] == pytest.approx(LAT) and s["relocated"]
    far = {**unsure, "points": [{"label": "HQ", "lat": LAT + 0.02, "lon": LON}]}
    _finish(ctx, {"sites": [far]}, "c2")
    assert Target.load(folder).sites["eps"]["status"] == NEEDS_REVIEW  # only once


OV = "overture:0b1c2d3e-0000-4000-8000-00000000abcd"


def test_overture_building_footprint_goes_into_the_manifest_as_geojson(env) -> None:
    _, manifests, folder = env
    t = Target.load(folder)
    t.sites["omega"] = {"id": "omega", "name": "Omega", "status": TODO, "lat": LAT, "lon": LON}
    t.save()
    ctx = {
        "turn": "complete",
        "target": "t",
        "sites": ["omega"],
        "extras": {"overture": {OV: AREA.wkt}, "anchors": {"omega": "node/2"}},
    }
    entry = {"id": "omega", "status": "done", "footprint": [OV], "points": [{"label": "Lobby", "osm": OV, "main": True}]}
    out = _finish(ctx, {"sites": [entry]})
    assert out["status"] == "complete" and "1 done" in out["summary"]
    row = json.loads((manifests / "sites_manifest_test_sites.json").read_text(encoding="utf-8"))[0]
    assert row["footprint"][0]["source"] == OV and row["footprint"][0]["geojson"]["type"] == "Polygon"
    assert row["anchor"] == "node/2"  # no OSM part or point, so the nearest OSM element scopes the build
    assert "osm" not in row["points"][0] and row["points"][0]["lat"] == pytest.approx(LAT, abs=0.003)


def test_an_overture_ref_not_from_the_list_fails_the_checks(env) -> None:
    _, _, folder = env
    t = Target.load(folder)
    t.sites["omega"] = {"id": "omega", "name": "Omega", "status": TODO, "lat": LAT, "lon": LON}
    t.save()
    ctx = {"turn": "complete", "target": "t", "sites": ["omega"], "extras": {"overture": {}, "anchors": {}}}
    entry = {"id": "omega", "status": "done", "footprint": [OV], "points": [{"label": "P", "lat": LAT, "lon": LON}]}
    out = _finish(ctx, {"sites": [entry]})
    assert out["status"] == "correct" and "must come from the list" in out["prompt"]
