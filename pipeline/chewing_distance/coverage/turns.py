"""
The two research turns. Each has a prompt builder and a `finish` that checks the reply
programmatically and merges it into the target's inventory and the collection manifest.
"""

from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from shapely import wkt as shapely_wkt
from shapely.geometry import Point, mapping
from shapely import transform
from shapely.ops import unary_union

from ..fetch.osm import parse_osm_ref, resolve_osm_geometries
from ..sites import load_site_registry
from .candidates import (
    CANDIDATE_RADIUS_M,
    format_candidates,
    merge_candidates,
    nearby_candidates,
    overture_buildings,
    site_scope,
)
from .target import DONE, EXCLUDED, MANIFESTS_DIR, NEEDS_REVIEW, TODO, Target, read_json, slug, write_json

STATUS_LINE = "End your reply with this exact final line:\nSIMPLE_AGENT_STATUS: NEXT"
INTRO = (
    "You are researching places for Chewing Distance, a walkability map that measures what people "
    "can reach on foot from a site (restaurants, shops, transit) using OpenStreetMap (OSM) data."
)
ANCHOR_MAX_M = 3000  # a footprint's distance from where discovery placed the site
POINT_MAX_M = 1000  # a point's distance from its footprint
RELOCATE_M = 400  # a needs_review reply this far from the center gets one more turn there
COLLECTIONS_PATH = MANIFESTS_DIR / "collections.json"


class ReplyError(ValueError):
    """The reply has no usable JSON: ask once for a corrected reply."""


# --- shared ----------------------------------------------------------------------------------------


def parse_reply(text: str) -> dict[str, Any]:
    """The last JSON object in the reply, from a ```json block or bare."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    candidates = blocks[::-1] or [text[text.find("{") : text.rfind("}") + 1]]
    for raw in candidates:
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    raise ReplyError("I couldn't find a valid JSON object in your reply.")


def _meters(a: Any, b: Any) -> float:
    """Distance in m between two lon/lat geometries (0 when they touch), locally projected."""
    c = a.centroid
    kx, ky = 111_320.0 * math.cos(math.radians(c.y)), 110_540.0

    def local(g: Any) -> Any:
        return transform(g, lambda coords: (coords - (c.x, c.y)) * (kx, ky))

    return local(a).distance(local(b))


_OVERTURE_REF = re.compile(r"^overture:[0-9a-f-]{36}$")


def _ref_or_none(value: Any) -> str | None:
    """An OSM ref (`way/123`) or an Overture building ref (`overture:<id>`), else None."""
    if isinstance(value, str) and _OVERTURE_REF.match(value.strip()):
        return value.strip()
    try:
        return parse_osm_ref(value) if value else None
    except ValueError:
        return None


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _attributes(raw: Any) -> dict[str, dict[str, Any]]:
    """Keep attributes that have a value and a source URL."""
    out = {}
    for k, v in (raw or {}).items() if isinstance(raw, dict) else []:
        if isinstance(v, dict) and v.get("value") not in (None, "") and str(v.get("source", "")).startswith("http"):
            out[str(k)] = {"value": v["value"], "source": v["source"]}
    return out


# --- discover --------------------------------------------------------------------------------------


def discover_prompt(t: Target) -> str:
    spec = t.spec
    known = sorted(t.sites.values(), key=lambda s: s["name"].lower())
    listed = [s for s in known if s["status"] != EXCLUDED]
    ruled_out = [s for s in known if s["status"] == EXCLUDED]
    lines = [INTRO, "", f"TARGET: {spec['title']}", f"DEFINITION: {spec['definition']}", ""]
    if spec["mode"] == "finite":
        lines += [
            "This target has a definitive list. Establish it from its authoritative source "
            "(the most recent edition) and return every member that is not already known below.",
        ]
    else:
        lines += [
            "This target has no definitive list. Find as many qualifying sites as you can that are "
            "not already known below. Use approaches different from the ones already tried "
            "(for example other lists, rankings, news, company or institution pages, maps, other "
            "sub-areas), and favor breadth over detail. Return only sites that clearly qualify: "
            "when few or none remain, a short or empty list is the right answer.",
        ]
    lines += ["", f"ALREADY KNOWN ({len(listed)}), do not return these:"]
    lines += [f"- {s['name']}" + (f", {s['city']}" if s.get("city") else "") for s in listed] or ["(none)"]
    if ruled_out:
        lines += [
            "",
            "RULED OUT EARLIER, with the reason. Skip these unless you find the reason is wrong; "
            "then return the site with sources that show it qualifies:",
        ]
        lines += [f"- {s['name']}: {s.get('reason', '')}" for s in ruled_out]
    if t.rounds:
        lines += ["", "APPROACHES ALREADY TRIED (new sites found):"]
        lines += [f"- {r['approach']} ({r['new']})" for r in t.rounds]
    attrs = spec.get("attributes") or {}
    lines += [
        "",
        "For each new site return:",
        '- "name", "city", "region" (state or province), "country" (ISO 3166 alpha-2)',
        "- \"lat\", \"lon\": the site's center, 5 decimals. Always give them: an approximate position "
        "from the street address is fine, since the pipeline checks it against OpenStreetMap",
        '- "osm": the OSM element for the whole site ("way/123" or "relation/456", or its main '
        "building), only if you verified it on openstreetmap.org",
        '- "sources": 1-3 URLs showing that it exists and qualifies',
    ]
    if attrs:
        lines.append(
            '- "attributes": any of these you find in passing, each {"value": ..., "source": "<url>"}: '
            + "; ".join(f"{k} ({v})" for k, v in attrs.items())
        )
    lines += [
        "Also list sites you ruled out because they clearly fall outside the definition (for example "
        "a factory, or closed), with the reason, so later rounds skip them. Don't rule out a site "
        "only because you couldn't find a source for a number.",
        "",
        "Return one JSON object in a ```json code block:",
        '{"approach": "<one line: the approaches you used>", "sites": [...], '
        '"ruled_out": [{"name": "...", "reason": "..."}]}',
        "Use null for OSM IDs, URLs and attribute values you could not verify; never invent them.",
        "",
        STATUS_LINE,
    ]
    return "\n".join(lines)


def _match(t: Target, name: str, osm: str | None) -> str | None:
    key = slug(name)
    for sid, s in t.sites.items():
        if slug(s["name"]) == key or (osm and s.get("osm") == osm):
            return sid
    return None


def finish_discover(t: Target, reply: dict[str, Any], now: int, cycle: str = "") -> str:
    done_before = next((r for r in t.rounds if cycle and r.get("cycle") == cycle), None)
    if done_before:  # a retried finish: this reply is already merged
        return f"discover {t.id}: {done_before['new']} new of {done_before['reported']} reported"
    sites = reply.get("sites")
    if not isinstance(sites, list):
        raise ReplyError('The JSON object needs a "sites" list (it may be empty).')
    rows = [s for s in sites if isinstance(s, dict) and str(s.get("name") or "").strip()]
    refs = {r for s in rows if (r := _ref_or_none(s.get("osm")))}
    geoms = resolve_osm_geometries(sorted(refs), missing_ok=True) if refs else {}
    taken = set(load_site_registry(MANIFESTS_DIR))

    new = 0
    for s in rows:
        name = str(s["name"]).strip()
        osm = _ref_or_none(s.get("osm"))
        lat, lon = _num(s.get("lat")), _num(s.get("lon"))
        if osm and osm not in geoms:
            osm = None  # unknown element: drop it, keep the site
        if osm:
            c = geoms[osm].centroid
            if lat is None or lon is None:
                lat, lon = c.y, c.x
            elif _meters(geoms[osm], _point(lat, lon)) > ANCHOR_MAX_M:
                osm = None  # the element is somewhere else; trust neither and let completion decide
        sid = _match(t, name, osm)
        if sid and t.sites[sid]["status"] != EXCLUDED:
            continue
        # New, or ruled out earlier and returned now with evidence: a later round may overrule.
        sid = sid or t.new_site_id(name, s.get("city"), taken)
        t.sites[sid] = {
            "id": sid,
            "name": name,
            "status": TODO,
            "city": s.get("city"),
            "region": s.get("region"),
            "country": s.get("country"),
            "lat": lat,
            "lon": lon,
            "osm": osm,
            "sources": [u for u in s.get("sources") or [] if isinstance(u, str) and u.startswith("http")],
            "attributes": _attributes(s.get("attributes")),
            "found_round": len(t.rounds) + 1,
            "updated_at": now,
        }
        new += 1
    for r in reply.get("ruled_out") or []:
        name = str((r or {}).get("name") or "").strip() if isinstance(r, dict) else ""
        if name and not _match(t, name, None):
            sid = t.new_site_id(name, None, taken)
            t.sites[sid] = {"id": sid, "name": name, "status": EXCLUDED, "reason": str(r.get("reason") or ""),
                            "updated_at": now}
    t.rounds.append(
        {
            "at": now,
            "cycle": cycle,
            "approach": str(reply.get("approach") or "unspecified")[:300],
            "reported": len(rows),
            "new": new,
        }
    )
    t.save()
    return f"discover {t.id}: {new} new of {len(rows)} reported"


def _point(lat: float, lon: float) -> Any:
    return Point(lon, lat)


# --- complete --------------------------------------------------------------------------------------


def complete_prompt(t: Target, site_ids: list[str]) -> tuple[str, dict[str, Any]]:
    """
    The prompt, plus what `finish_complete` needs from it: the geometry of every Overture
    building listed (`overture`) and each site's nearest OSM element (`anchors`), which scopes
    the build when a footprint has no OSM part.
    """
    spec = t.spec
    attrs = spec.get("attributes") or {}
    lines = [
        INTRO,
        "",
        f"TARGET: {spec['title']}",
        f"DEFINITION: {spec['definition']}",
        "",
        "For each site below, define:",
        '- "footprint": the OSM elements that make up the site. Use one site-wide area or relation '
        "if OSM has one (multi-part areas and relations are welcome); otherwise list the main "
        "buildings, which is just as good: don't mark a site needs_review only because OSM has no "
        "site-wide area. Pick from the candidates listed under the site whenever you can; any other OSM "
        "ID must be one you opened on openstreetmap.org.",
        '- "points": 2-6 places where people start walking: the main entrance or main building, a '
        'visitor center, an on-site transit stop. Each is {"label": "...", "osm": "<ref>"} or '
        '{"label": "...", "lat": ..., "lon": ...}. Mark exactly one with "main": true: where a '
        "typical person walks out of the site. Building centroids are fine.",
        '- "short_name": up to 20 characters.',
    ]
    if attrs:
        lines.append(
            '- "attributes": any of these you can find quickly, each {"value": ..., "source": "<url>"}: '
            + "; ".join(f"{k} ({v})" for k, v in attrs.items())
            + ". Skip what you can't find."
        )
    lines += [
        '- "status": "done" when the footprint and points are right; "needs_review" when you are '
        "unsure, with the reason, and with points at the site's real location if you found it (the "
        "center given below can be wrong, and the site then comes back with candidates from there); "
        '"excluded" when the site does not qualify under the definition '
        "after all (closed, not built yet, out of scope), with the reason.",
    ]
    located = [sid for sid in site_ids if t.sites[sid].get("lat") is not None]
    with ThreadPoolExecutor(max_workers=len(located) or 1) as pool:  # a batch must fit in prepare's 2-minute limit
        candidates = dict(zip(located, pool.map(lambda sid: _site_candidates(t.sites[sid]), located)))
    for i, sid in enumerate(site_ids, 1):
        s = t.sites[sid]
        where = ", ".join(x for x in (s.get("city"), s.get("region"), s.get("country")) if x)
        lines += ["", f"SITE {i}: id {sid}: {s['name']}" + (f", {where}" if where else "")]
        if s.get("lat") is not None:
            lines.append(f"Approximate center: {s['lat']:.5f}, {s['lon']:.5f}" + (f" ({s['osm']})" if s.get("osm") else ""))
        if s.get("sources"):
            lines.append("Sources: " + " ".join(s["sources"]))
        if s.get("reason"):
            lines.append(f"Earlier review note: {s['reason']}")
        if s.get("lat") is not None:
            cands = candidates[sid]
            lines.append(
                f"Candidates within {CANDIDATE_RADIUS_M} m: OSM elements (way/..., node/...) and Overture "
                "buildings (overture:...), as ref, name [tags], area, distance:"
            )
            lines.append(format_candidates(cands))
        else:
            lines.append("No location yet: find the site's OSM elements yourself.")
    lines += [
        "",
        "Return one JSON object in a ```json code block:",
        '{"sites": [{"id": "...", "status": "done", "reason": "...", "short_name": "...", '
        '"footprint": ["way/..."], "points": [{"label": "...", "osm": "way/...", "main": true}], '
        '"attributes": {}}]}',
        "Include every site above. Use null for anything you could not verify.",
        "",
        STATUS_LINE,
    ]
    extras = {
        "overture": {c["osm"]: c["wkt"] for cands in candidates.values() for c in cands if "wkt" in c},
        "anchors": {
            sid: next((c["osm"] for c in cands if not c["osm"].startswith("overture:")), None)
            for sid, cands in candidates.items()
        },
    }
    return "\n".join(lines), extras


def _site_candidates(s: dict[str, Any]) -> list[dict[str, Any]]:
    osm = nearby_candidates(s["lat"], s["lon"], site_scope(s))
    return merge_candidates(osm, overture_buildings(s["lat"], s["lon"]))


def _check_site(s: dict[str, Any], entry: dict[str, Any], geoms: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    footprint = [_ref_or_none(r) for r in entry.get("footprint") or []]
    points = [p for p in entry.get("points") or [] if isinstance(p, dict)]
    if not footprint:
        errs.append("needs a footprint")
    if not points:
        errs.append("needs at least one point")
    for raw, ref in zip(entry.get("footprint") or [], footprint):
        if ref is None:
            errs.append(f"footprint part {raw!r} is not a ref like way/123 or overture:<id>")
        elif ref not in geoms:
            errs.append(f"{ref} does not exist (OSM refs must exist; overture refs must come from the list)")
        elif geoms[ref].geom_type not in ("Polygon", "MultiPolygon"):
            errs.append(f"{ref} is not an area, so it can't be a footprint part")
    parts = [geoms[r] for r in footprint if r in geoms and geoms[r].geom_type in ("Polygon", "MultiPolygon")]
    union = unary_union(parts) if parts else None
    if union is not None and s.get("lat") is not None and _meters(union, _point(s["lat"], s["lon"])) > ANCHOR_MAX_M:
        errs.append(f"the footprint is more than {ANCHOR_MAX_M} m from the site's location")
    for p in points:
        label = str(p.get("label") or "").strip()
        if not label:
            errs.append("every point needs a label")
            continue
        ref = _ref_or_none(p.get("osm"))
        if p.get("osm") and ref not in geoms:
            errs.append(f"point {label!r}: {p.get('osm')} does not exist")
            continue
        geom = geoms[ref] if ref else None
        if geom is None:
            lat, lon = _num(p.get("lat")), _num(p.get("lon"))
            if lat is None or lon is None:
                errs.append(f"point {label!r} needs an osm ref or lat/lon")
                continue
            geom = _point(lat, lon)
        if union is not None and _meters(union, geom) > POINT_MAX_M:
            errs.append(f"point {label!r} is more than {POINT_MAX_M} m from the footprint")
    if sum(1 for p in points if p.get("main")) > 1:
        errs.append('only one point can be "main"')
    return errs


def finish_complete(
    t: Target,
    site_ids: list[str],
    reply: dict[str, Any],
    now: int,
    *,
    final: bool,
    extras: dict[str, Any] | None = None,
) -> str | dict:
    """
    Merge a complete reply. Returns a summary, or, when some sites fail the checks and this is
    not the final attempt, `{"correct": prompt}` asking for one corrected reply.
    """
    entries = {str(e.get("id")): e for e in reply.get("sites") or [] if isinstance(e, dict)}
    refs = set()
    for e in entries.values():
        refs |= {r for r in map(_ref_or_none, e.get("footprint") or []) if r}
        refs |= {r for p in e.get("points") or [] if isinstance(p, dict) if (r := _ref_or_none(p.get("osm")))}
    extras = extras or {}
    osm_refs = sorted(r for r in refs if not r.startswith("overture:"))
    geoms = resolve_osm_geometries(osm_refs, missing_ok=True) if osm_refs else {}
    geoms |= {r: shapely_wkt.loads(w) for r, w in (extras.get("overture") or {}).items() if r in refs}

    problems: dict[str, list[str]] = {}
    for sid in site_ids:
        e = entries.get(sid)
        if e is None:
            problems[sid] = ["missing from the reply"]
        elif e.get("status") not in (DONE, NEEDS_REVIEW, EXCLUDED):
            problems[sid] = ['status must be "done", "needs_review" or "excluded"']
        elif e["status"] == DONE:
            if errs := _check_site(t.sites[sid], e, geoms):
                problems[sid] = errs
    if problems and not final:
        lines = ["Some sites failed automatic checks against OpenStreetMap:"]
        for sid, errs in problems.items():
            lines.append(f"- {sid}: " + "; ".join(errs))
        lines += [
            "",
            "Fix them (or mark a site needs_review with the reason) and send the whole JSON object "
            "again in a ```json code block.",
            "",
            STATUS_LINE,
        ]
        return {"correct": "\n".join(lines)}

    done = []
    for sid in site_ids:
        s, e = t.sites[sid], entries.get(sid) or {}
        s["updated_at"] = now
        s["attributes"] = {**s.get("attributes", {}), **_attributes(e.get("attributes"))}
        if sid in problems:
            s["status"], s["reason"] = NEEDS_REVIEW, "automatic checks: " + "; ".join(problems[sid])
            _relocate(s, e, geoms)
            continue
        s["status"] = e["status"]
        s["reason"] = str(e.get("reason") or "")
        if e["status"] != EXCLUDED:
            s["footprint"] = [r for r in map(_ref_or_none, e.get("footprint") or []) if r]
            s["points"] = [p for p in e.get("points") or [] if isinstance(p, dict)]
            s["short_name"] = str(e.get("short_name") or "")[:20] or None
        if e["status"] == DONE:
            union = unary_union([geoms[r] for r in s["footprint"]])
            s["lat"], s["lon"] = round(union.centroid.y, 6), round(union.centroid.x, 6)
            _keep_overture_geometry(s, geoms, (extras.get("anchors") or {}).get(sid))
            done.append(sid)
        else:
            _relocate(s, e, geoms)
    write_manifest(t)
    t.save()
    c = {k: sum(1 for sid in site_ids if t.sites[sid]["status"] == k) for k in (DONE, NEEDS_REVIEW, EXCLUDED)}
    return f"complete {t.id}: {c[DONE]} done, {c[NEEDS_REVIEW]} needs_review, {c[EXCLUDED]} excluded"


def _keep_overture_geometry(s: dict[str, Any], geoms: dict[str, Any], anchor: str | None) -> None:
    """
    Overture outlines go into the manifest as GeoJSON parts and Overture points as coordinates.
    A site with no OSM part or point is scoped by its nearest OSM element (`anchor`).
    """
    s["overture_parts"] = {r: mapping(geoms[r]) for r in s["footprint"] if r.startswith("overture:")}
    for p in s["points"]:
        ref = _ref_or_none(p.get("osm"))
        if ref and ref.startswith("overture:"):
            rp = geoms[ref].representative_point()
            p.pop("osm")
            p["lat"], p["lon"] = round(rp.y, 6), round(rp.x, 6)
    has_osm = any(not r.startswith("overture:") for r in s["footprint"]) or any(p.get("osm") for p in s["points"])
    s["anchor"] = None if has_osm else anchor


def _relocate(s: dict[str, Any], entry: dict[str, Any], geoms: dict[str, Any]) -> None:
    """
    A site sent without a location, or with a wrong one, got the wrong OSM candidates. If a
    needs_review reply places it (no center, or over RELOCATE_M away), move it there and send it
    back to `todo` once, so the next turn chooses from the candidates around the real location.
    """
    if s["status"] != NEEDS_REVIEW or s.get("relocated"):
        return
    found = [geoms[r] for r in map(_ref_or_none, entry.get("footprint") or []) if r in geoms]
    for p in entry.get("points") or []:
        if not isinstance(p, dict):
            continue
        if (ref := _ref_or_none(p.get("osm"))) in geoms:
            found.append(geoms[ref])
        elif (lat := _num(p.get("lat"))) is not None and (lon := _num(p.get("lon"))) is not None:
            found.append(_point(lat, lon))
    if not found:
        return
    c = unary_union(found).centroid
    if s.get("lat") is not None and _meters(c, _point(s["lat"], s["lon"])) <= RELOCATE_M:
        return
    s["lat"], s["lon"] = round(c.y, 6), round(c.x, 6)
    s["status"], s["relocated"] = TODO, True
    s["reason"] = "moved to where the previous turn placed it: " + (s.get("reason") or "")


# --- manifest ---------------------------------------------------------------------------------------


def manifest_row(t: Target, s: dict[str, Any]) -> dict[str, Any]:
    points = []
    for p in s["points"]:
        q: dict[str, Any] = {"label": str(p["label"]).strip()}
        if ref := _ref_or_none(p.get("osm")):
            q["osm"] = ref
        else:
            q["lat"], q["lon"] = _num(p["lat"]), _num(p["lon"])
        if p.get("main"):
            q["main"] = True
        points.append(q)
    parts = s.get("overture_parts") or {}
    row = {
        "id": s["id"],
        "name": s["name"],
        "short_name": s.get("short_name") or s["name"][:20],
        "city": s.get("city") or "",
        "state": s.get("region") or "",
        "country": s.get("country") or "",
        "lat": s["lat"],
        "lon": s["lon"],
        "collection": t.collection,
        "footprint": [{"geojson": parts[r], "source": r} if r in parts else r for r in s["footprint"]],
        "points": points,
    }
    if s.get("anchor"):
        row["anchor"] = s["anchor"]
    if s.get("attributes"):
        row["attributes"] = {k: v["value"] for k, v in s["attributes"].items()}
    return row


def write_manifest(t: Target) -> None:
    """Rewrite the collection manifest from the inventory's done sites; keep rows written by hand."""
    rows = {r["id"]: r for r in read_json(t.manifest_path, [])}
    for s in t.sites.values():
        if s["status"] == DONE and s.get("footprint"):
            rows[s["id"]] = manifest_row(t, s)
        elif s["status"] != DONE and s.get("footprint") is not None:
            rows.pop(s["id"], None)  # a site this plugin wrote that has since lost its done status
    write_json(t.manifest_path, list(rows.values()))
    ensure_collection(t, list(rows))


def ensure_collection(t: Target, site_ids: list[str]) -> None:
    doc = read_json(COLLECTIONS_PATH, {"collections": []})
    cols = doc["collections"]
    spec = t.spec["collection"]
    col = next((c for c in cols if c["id"] == spec["id"]), None)
    if col is None:
        col = {
            "id": spec["id"],
            "name": spec.get("name", t.spec["title"]),
            "short_name": spec.get("short_name", t.spec["title"]),
            "kind": "site",
            "description": spec.get("description", t.spec["definition"]),
            "default_metric": "border_10m_broad",
            "denominator": "none",
            "manifest_files": [t.manifest_path.name],
            "count": 0,
            "site_ids": [],
            "slices": [],
            "display": spec.get("display") or {"title": t.spec["title"], "rank": None, "enrollment": None},
        }
        cols.append(col)
    if t.manifest_path.name not in col["manifest_files"]:
        col["manifest_files"].append(t.manifest_path.name)
    col["site_ids"] = list(dict.fromkeys([*col["site_ids"], *site_ids]))
    col["count"] = len(col["site_ids"])
    write_json(COLLECTIONS_PATH, doc)
