# Research pilot prompts (historical feasibility study)

This November 2026 experiment informed the current [coverage workflow](../research/README.md). The prompts and results are retained as historical methodology, not as the current operating instructions.

Paste each prompt into a fresh ChatGPT conversation (web browsing on). Save the full reply. We
check the answers by hand and against OpenStreetMap, then decide what the adapter can rely on.

What we're testing:

1. **Discovery.** Can it build a sensible, sourced candidate list for an open-ended target?
2. **Site completion.** Can it give accurate footprints, named points and denominators?
   - footprints: OSM element IDs, or failing that, coordinates;
   - named points: entrances, main buildings;
   - denominators: on-site staff.
3. **Enumeration.** Can it reproduce a definitive list with its source?

---

## Prompt 1: Discovery (open-ended target)

```text
You are researching sites for a walkability map that measures what people can reach on foot from where they work.

TARGET: "Big tech campuses in the San Francisco Bay Area": sites where a large technology company has a major office campus or headquarters with roughly 1,000+ employees working on site. Include sites in the Peninsula, South Bay, East Bay and San Francisco. A site is one contiguous campus (a company with two separate campuses in different cities has two sites). Exclude data centers, retail stores, small satellite offices and sites that are closed or only planned.

TASK: Find as many qualifying sites as you can. Use several different discovery approaches (for example: lists of largest Bay Area employers, company "locations"/careers pages, local business journal lists, news about campus openings/closures, maps), and say which approaches you used.

For each site return:
- company (parent company if different), site name (e.g. "Googleplex", "Apple Park")
- city
- approximate center latitude/longitude (decimal degrees, 5 places)
- status: operating / closed / planned, with the date of your most recent evidence
- estimated on-site employees, if any source states it (with source), otherwise null
- 1-3 source URLs that support the site existing and qualifying
- confidence: high / medium / low, with a one-line reason

Then list:
- borderline sites you excluded and why
- approaches you did NOT try that would likely find more sites

Return everything as one JSON object:
{"approaches_used": [...], "sites": [...], "excluded": [...], "untried_approaches": [...]}
Do not invent coordinates, counts or URLs. Use null for anything you could not find.
```

## Prompt 2: Site completion (footprints, named points, denominators)

```text
You are preparing exact site definitions for a walkability map that computes walking times from a workplace to nearby restaurants, shops and transit.

For EACH of these sites:
1. Googleplex (Google), Mountain View, CA
2. Apple Park (Apple), Cupertino, CA
3. Meta headquarters (Menlo Park, CA, the Classic Campus and MPK buildings around Hacker Way / Willow Road)

Return:
a) footprint_parts: the parts that make up the campus. A part is one OpenStreetMap element (a building, a campus/landuse area, or a site relation) that belongs to the company's campus. For each part give:
   - osm: "way/<id>" or "relation/<id>" (verify it by opening https://www.openstreetmap.org/way/<id> or /relation/<id> and confirming the name/location)
   - name as shown in OSM (or null)
   - representative latitude/longitude
   - if you cannot find an OSM element, give osm: null and the latitude/longitude of the building instead
   Prefer one campus-wide area if OSM has one; otherwise list the main buildings. Mark which parts are publicly accessible vs employees-only if known.
b) named_points: 2-6 important points where people start walking: main entrances, visitor center, main buildings, transit stop/shuttle stop on campus. Each: label, short_label (max 20 chars), latitude/longitude, kind (entrance / building / visitor_center / transit / other), and a source URL or "osm:<type>/<id>".
c) main_point: which named point best represents "walking out of the office" for a typical employee, and why.
d) denominators: on-site employee count (and/or capacity) with value, as_of date, and source URL. null if no source gives a number.
e) on_site_private_amenities: employee-only cafeterias or cafes inside the campus that a public map would show but the public cannot use (names + coordinates if known).
f) status: operating / closed / planned, with as_of date.
g) notes: anything that would make walking-time measurement misleading (gated perimeter, campus split by a highway, shuttles, etc.).

Return one JSON object: {"sites": [{"site": "...", "footprint_parts": [...], "named_points": [...], "main_point": "...", "denominators": [...], "on_site_private_amenities": [...], "status": {...}, "notes": "..."}]}
Every coordinate and OSM ID must come from something you actually opened. Use null rather than guessing.
```

## Prompt 3: Enumeration (finite target)

```text
TARGET: The hospitals on the most recent U.S. News & World Report "Best Hospitals Honor Roll".

1. State which edition (year) is the most recent you can verify, and the source URL.
2. List every hospital on that Honor Roll, in rank order. For each: rank, official hospital name, health system, city, state, main campus street address, and approximate main-entrance latitude/longitude (5 decimals) with the source of the coordinates.
3. Say whether you are confident the list is complete (exactly the number of hospitals the source says the Honor Roll has), and note any ties or ambiguities (e.g. one Honor Roll entry that covers several campuses).

Return one JSON object: {"edition": ..., "source_url": ..., "expected_count": ..., "hospitals": [...], "complete": true/false, "ambiguities": [...]}
Use null for anything you could not verify. Do not guess coordinates.
```

---

## How we'll grade the replies

- **Discovery:** precision (sites that really qualify), rough recall (compared with a known list we assemble by hand), source quality, and whether the approaches were actually different.
- **Site completion:**
  - OSM IDs that resolve to the right object (checked mechanically through QLever);
  - coordinates within about 50 m of the real entrance;
  - honest nulls instead of invented values.
- **Enumeration:** the right edition, the exact count, and no invented entries.

---

## Results (2026-11-19, ChatGPT web, "High" setting)

| Test | Time | Outcome |
|---|---|---|
| 1. Discovery (Bay Area big tech) | 11 min | 65 sites (43 high, 21 medium, 1 low confidence). 18 sensible exclusions with reasons (factories, biotech, closed or planned offices). 10 untried approaches listed. 26/65 had no coordinates; 4/65 had staff counts. |
| 2. Site completion (Google, Apple, Meta) | 8 min | **All 29 cited OSM IDs resolve to the named object.** Claimed points are 0–19 m from the object's centroid (landuse areas 48–129 m, which is expected). Nothing invented. Nulls were honest. Staff counts were old (2017, 2022) and explicitly caveated. |
| 3. Enumeration (Honor Roll) | not recorded | 2026–27 edition, 20 hospitals, alphabetical (U.S. News has no ranks), with 3 independent sources. The 5 OSM-backed coordinates checked were 5–16 m from the hospital objects. Multi-campus entries (NYP, UCSD, UCSF, Mayo Rochester, NYU) were flagged rather than guessed. |

Observed weaknesses:

- **Too narrow on multi-part footprints.** It rejected OSM `relation/7695843` ("Google", a three-part commercial multipolygon) as "not a clean boundary" and used only buildings 40–43. Fix: tell it multi-part relations and areas are welcome.
- **Main points are building centroids, not doors.** That's fine for us, since we snap to the walk network, but the prompt should say so.
- **Staff counts are usually unavailable or stale.** Denominators must be optional, and rankings for these collections must work on absolute counts.
- **Discovery leaves coordinates null for about 40% of sites.** The completion step fills them, as designed.
- **Its scope judgments**, such as excluding biotech, need to be written into the target definition so they stay consistent across rounds.
