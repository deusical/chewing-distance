# Frontend architecture and roadmap

Chewing Distance uses three direct analytical workspaces: Explorer, Rankings and Compare. The design prioritizes compact controls, information density, responsive layouts, accessible interaction and reproducible URLs rather than a separate mandatory discovery homepage.

## Implemented

- Explorer: interactive walking network, mapped site boundaries, point presets, custom origins, category lenses, POI directory and route inspection.
- Rankings: collection-driven filtering, linked table/map/scatter selection, split and focused views, metric queries, requirements, custom columns and CSV export.
- Compare: explicit selection of up to four sites with no automatic eviction, accessibility curves and spatial comparison, shared comparison settings and preserved Explorer context.
- Shared responsive workspace layout, controls and design tokens; Base UI overlays and segments; Storybook catalog of actual components.
- Generalized accessibility metrics with exact indexed intervals, explicit unavailable/censored results and optional hash-matched arrival sidecar.

See [metric engine](METRIC_ENGINE.md) and [UI foundations](DESIGN_SYSTEM.md) for the detailed contracts. The earlier [design study](FRONTEND_DESIGN_STUDY.md) records alternatives that were not adopted.

## Continuing work

- Incrementally migrate remaining duplicated controls and simplify view-specific styling.
- Improve loading, empty states, narrow layouts, long names and keyboard/touch interaction.
- Extend automated visual and interaction tests using representative fixtures and the live-data development proxy.
- Evaluate additional analytical capabilities only when coverage and metric availability can support their semantics. Do not interpolate missing metrics or present approximations as exact.

## Validation

Run TypeScript checks, frontend unit tests, the production build and Storybook build. For layout and routing changes, inspect the loaded app in both themes and across representative viewport sizes, verify deep links and browser navigation, and exercise both school and non-school sites. Use deterministic fixtures for regression checks and the published data proxy for live smoke testing. Keep prototype artifacts out of the repository.
