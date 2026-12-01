# Frontend design study — decision proposal

Status: superseded by a polish-first direction. Retained as an exploration of alternatives, not an implementation plan.
Date: 2026-11-29

## Current direction

Keep the existing Explorer, Rankings, and Compare workspaces, the direct map-first entry, compact controls, information density, and shareable URLs. The alternate atlas layouts introduced unnecessary structural change relative to the project's goals for a direct analytical interface. Focus on typography, spacing, active and focus states, clarity of copy, useful loading/empty states, long names, and mobile ergonomics. Preserve every existing control and the analytical behavior. Review refinements in the actual app before adopting larger changes.

## Problem

Chewing Distance has 623 published places across five collections. The current default is the Berkeley walking map; rankings and comparisons are separate workspaces. The discovery experience needs to make coverage and the core walking-network distinction visible without introducing a compulsory homepage.

## Designs evaluated

A. Geographic atlas: large overview map and browse rail. Strong spatial discovery; weak immediate explanation of walking access.
B. Collection journal: collection cards and editorial comparisons. Clear coverage and context; extra navigation before walking map.
C. Place first: walking network and origin controls immediately visible. Strong for known-site tasks; default example biases discovery.
D. Three-column atlas: browse rail, regional map, site inspector. Too many simultaneous panels on common desktop sizes; poor mobile fit.
E. Focused atlas: overview map, compact collection filter/list rail, dismissible contextual preview, then a dedicated local walking workspace. Mobile uses a map and a compact sheet beneath it. E is the leading hypothesis after visual comparison and revision, not a validated product decision.

Two independent reviewers favored visible global search, deliberate comparison selection, preserved return context, and explicit distinction between point and boundary metrics. They differed on the initial experience: map-first vs hybrid discovery. Offline HTML prototypes were used to compare the alternatives. The regional maps and network lines in those studies are schematic, not live routing. Five example sites' 10-minute metrics came from the published index.

## Historical proposal (not adopted)

1. Build a new discovery view behind a development-only route or flag. Keep the current views and deep links available. Reuse collection profiles, URL state, search indexing and existing Leaflet code. Fit the initial geographic scope to available sites; offer US / Bay Area and collection filters, count-only clusters, and a list with a clearly labeled metric. Unknown data must remain unknown.
2. Select a site to show a concise preview (name, location, category, point and boundary counts, explore and compare actions). Pan or fit the map to avoid covering selected pins. On mobile use a map/list toggle and expandable bottom sheet with touch and keyboard access. No auto-selection of Berkeley or Apple Park on first visit; optionally offer a clearly labeled example.
3. Transition into Explorer without losing map bounds, list position, collection, category or search. Preserve current precise routing, origin presets, custom origins, walking budget, directory and advanced controls. Expose primary controls and venue results earlier. Explain boundary semantics at the point of use.
4. Start comparison selection empty, allow 2–4 deliberate selections and prevent silent eviction. Preserve comparison state across views and existing shared URLs. Keep current curves and tables; prototype synchronized maps separately.
5. Keep collection rankings as their own accessible mode. Simplify terminology and add collection-aware metadata; retain sorting, scatter and advanced metrics.
6. Apply a consistent cartographic design system (contrast, responsive spacing, typographic hierarchy, map color semantics, dark mode). Avoid a wholesale framework rewrite.

## Acceptance scenarios

- Find Stanford or Apple Park directly using visible search, without a mandatory collection choice.
- Browse Bay Area tech campuses geographically, select a site, see both origin metrics, open walking map and return to the same scope.
- Browse Honor Roll hospitals by collection and reach an existing ranking without geography getting in the way.
- Compare Apple Park and Googleplex under consistent point/boundary settings. Counts at the published snapshot: point 2 and 20; boundary 91 and 60.
- Change a local origin and walking budget; select a venue and display its exact route. Ensure loading, unavailable metrics and empty states are distinguishable.
- Verify shared deep links, browser Back/Forward, keyboard navigation, mobile widths, and existing production data and routing tests.

## Open questions

Whether a full national map should be the default initial scope, whether the initial view should show a labeled example or no selected site, and whether comparison merits side-by-side maps. Test with real maps and representative users before finalizing. The earlier local prototype could not fetch the remote production index in its browser context; do not assume a served HTML page implies the application is usable. Verify the data load and actual UI in the browser before reporting a preview as working.
