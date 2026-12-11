# Chewing Distance UI foundations

Run `npm ci` from `web/`, then `npm run storybook` (localhost:6007).
`npm run build:storybook` builds the ignored standalone catalog. Stories use
fixed illustrative fixtures rather than live data; Storybook is not deployed.
Select dark or light from the theme toolbar. Direct iframe URLs such as
`/iframe.html?id=foundations-controls--actions&viewMode=story&globals=theme:dark`
are convenient for automated component inspection.

## Canonical sources

| Need | Source under web/src |
| --- | --- |
| Semantic colors, spacing, radius, control heights, stacking | styles/tokens.css |
| Shared controls, fields, panels, overlay styles | styles/ui.css |
| Shared app/story CSS entry | styles/index.css |
| Buttons, labeled icon buttons, native fields, segments, toolbar, panel | components/ui/Controls.tsx |
| Accessible anchored popovers and modal dialogs | components/ui/Overlays.tsx |
| Metric query fields and validation | components/QueryFields.tsx |
| Measurement and query editors | components/MeasurementPicker.tsx, RequirementsPanel.tsx |
| Pane resize and expand | components/WorkspaceControls.tsx |
| Catalog examples | components/ui/Controls.stories.tsx, components/Analysis.stories.tsx |

## Design rules

- Reuse real components, not lookalikes. Native controls retain native keyboard,
  touch and form behavior. Base UI handles complex overlay positioning, focus,
  dismissal and segmented selection. Do not add a competing primitive library.
- Outlined actions are prominent commands; quiet actions are contextual.
  Use IconButton with an accessible label for icon-only actions. Use controlled
  SegmentedControl for mutually exclusive settings, not for genuine navigation.
- Name a select or input with Field: its label sits inside the box, before the
  value, never as a small caption beside it. Use LabeledSwitch for two or three
  short choices (From: Boundary | Main point). Self-describing filters such as
  "All States" need no label.
- Every typed field uses one box: `Select`/`Input` (`.select-input`) or
  `.search-box` for search, which draws its magnifier inside the box. Fields
  are fill only, like chips; the outline appears on hover and focus. Do not
  add icons beside fields or one-off input styles. The command palette input
  is the only borderless field: the whole dialog header is its box.
- Never render a native `<select>`: its open list is drawn by the platform
  and ignores the theme. Use `Select` (Base UI), which takes the same
  `<option>`/`<optgroup>` children and opens the app's own list.
- Use semantic colors and shared spacing/radius tokens. Accent color signals
  focus, selection and interaction, not decoration. Keep one visible focus ring.
- Use one panel surface and one separation line. View CSS owns placement, not
  component appearance. Preserve responsive gutters and scrolling.
- Keep metric semantics, URL state, collection taxonomy and routing outside
  primitives. Keep Explorer, Rankings and Compare direct analytical workspaces.
- For shared component changes, inspect the story and real app consumers in
  both themes, including keyboard focus, disabled states and narrow viewports.
  Update relevant stories; run typecheck, tests, app build and Storybook build.

## Scope

The shared UI foundation provides primitives for collection selection, global
search, Compare switches and analytical controls. Legacy classes are retained
where needed for compatibility, not as a parallel design system. Domain
calculation and routing logic are unchanged. Further component migrations,
table refactoring, persistent visual testing and broader agent skills are
separate follow-up work.

The Storybook dependency override for the TypeScript docgen plugin replaces its
older glob dependency with the newer plugin release. Keep the override until
Storybook adopts a patched dependency, and verify the catalog build when updating it.
