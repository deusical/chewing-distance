# Frontend verification

Use the real application and actual production components, not a parallel demo UI.
The goal is evidence-led design, not more dependencies or pixel-perfect approval of
every existing UI decision.

## Run locally

From `web/`:

```sh
npm ci
npx playwright install chromium
npm run typecheck
npm test
npm run test:e2e
```

The app suite builds a separate fixture-only application in ignored `dist-e2e/` and
starts a localhost preview on port 5190. It does not use the production data URL,
publish data, or change the existing production build. For agent iteration use
`npm run dev:e2e` (or `npm run serve:e2e` for a stable compiled preview). To reuse an
explicitly started fixture preview set `CD_E2E_REUSE_SERVER=1` locally; never use a
live-data server for deterministic tests. Use `npm run test:e2e -- --grep "pattern"`
for a targeted check. Open the HTML report with `npm run test:e2e:report`; failure
traces and screenshots are under `test-results/`.

The default browser suite is deliberately small: four product workflows (including
keyboard navigation and sorting), five accessibility checks and eight responsive
geometry cases. CI runs this suite, not visual captures or a Storybook render matrix.
Keep Storybook as an interactive inspection tool (`npm run storybook`) and build it
with `npm run build:storybook` when changing its configuration or stories.

## Fixture contract

The isolated Vite configuration serves `/__fixture_data/`. Every site in it is
synthetic: two generated street grids in the older single-bundle format and four
split-bundle sites. Synthetic positive,
zero and missing food coverage use deterministic graph and POI SHA-256 hashes
and an arrival index with 30-second bins. Test-only data is never published.
The test context blocks live requests and substitutes a neutral SVG for external
map tiles. It tests actual map controls, overlays and geometry, not real-world
basemap cartography. Use a separate live-data smoke for cartographic judgment.

## Visual baselines

`npm run test:visual` captures six representative states on demand: the four desktop
views in dark theme and Rankings and Compare Maps on narrow mobile in light theme.
`npm run test:visual:compare`
compares with references in `e2e/snapshots/` on your machine (ignored by Git). Create
them with `npm run test:visual:compare -- --update` before starting a change. Windows
and Linux rasterization are not interchangeable.

The pre-existing Python geometry probe remains an optional live-data diagnostic
for the larger published catalog. Do not run it routinely alongside the fixture
geometry suite.

Add a test only when it protects a distinct, important behavior or a real
regression. Prefer unit tests for calculations and contracts; fold related browser
assertions into existing journeys. Avoid multiplying tests by every viewport, theme,
or component state without a concrete risk to justify it.

## Agent workflow

1. Read the design-system guide and relevant product constraints.
2. Identify user tasks and inspect actual app and relevant Storybook states before changing code.
3. Use fixture mode to reproduce interactions. Record exact URLs, viewport, theme,
   state, measured geometry and screenshots. Use traces for regressions.
4. For meaningful UI changes have an independent agent inspect both before/after
   captures and exercise the workflow. Give the reviewer the product goal, not
   your preferred design conclusion.
5. Separate functional/accessibility failures from subjective product design
   issues. Prioritize actionable findings with evidence; retain unresolved limits.
6. Make focused changes, run targeted tests and repeat the review. Run the full
   browser suite before requesting merge. Do not remove functionality to simplify UI.
7. Report tests, screenshots, regressions, deferred findings and any intentional
   baseline changes. Live map review is supplemental; do not depend on live data in CI.

Use axe checks for objective accessibility violations, but also inspect keyboard
navigation, focus visibility and restoration, contrast and touch ergonomics.
Automated testing is not a substitute for usability judgment or physical-device
testing. Prefer the existing Playwright interface; CLI experiments are optional.

### Layout change acceptance

For changes to pane boundaries or compact controls, inspect live screenshots after
each material visual revision, not only the final build. Exercise the visible
resize grip in both directions from the untouched default, after resizing, and
after reset. Verify its center is on the actual pane seam and the content remains
scrollable. For popovers, compare closed and open layouts, keyboard focus and
Escape restoration. Check light and dark themes, default and widened desktop
panes, narrow portrait and short landscape. Before reporting a preview ready,
verify these interactions at the exact development URL used by the reviewer.
