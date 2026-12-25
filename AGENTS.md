# Chewing Distance — Repository Guide

## Engineering and release rules

- Keep main releasable: focused branches, reviewed PRs, passing CI, squash merges.
- Prefer simple, cohesive modules and existing dependencies. Separate UI, state,
  domain logic and data access. Remove replaced code; avoid speculative abstractions.
- Preserve behavior and contracts unless intentionally changing them. Test important
  regressions, not every combination. Seek independent review for substantive
  changes; inspect real browser states for UI work.
- Merging to main deploys the app to production: merge only with explicit
  authorization and never bypass gates. Private source sync and public dataset
  publication are separate; merge authorization never covers them. Follow
  [release procedures](docs/RELEASING.md).

## Development

See the [contributor guide](CONTRIBUTING.md) for a clean-checkout setup, test
commands, and the repository structure in [README.md](README.md).

- **No data in Git.** Manifests, research targets and curated bundles are ignored files at their
  usual paths. Run `chewing-distance data pull` before data work and `chewing-distance data push`
  after it; a new worktree has no data until you pull. Never force-add them.
- Ingestion, graph construction, metrics and validation: pipeline/chewing_distance/.
- The generated split release defaults to pipeline/data_out/ (ignored by Git).
- The app reads the published release at runtime. See [docs/DATA.md](docs/DATA.md).
- Worktrees can share raw caches through `CD_SHARED_PIPELINE_DIR`; see [CONTRIBUTING.md](CONTRIBUTING.md).

Run `python -m pytest tests` for code changes. Use
`chewing-distance validate --data-dir <release-dir>` for a complete generated release.

### Data

- To add a collection or refresh data, follow [docs/ADDING_DATA.md](docs/ADDING_DATA.md).
- Every exported dataset must pass `chewing_distance.validate`. Read [docs/DATA_INVARIANTS.md](docs/DATA_INVARIANTS.md) before changing the export, the metrics or the validator.
- Every unrestricted POI is counted once, under its primary type only.

### Coverage research (`research/`)

A Research Worker Supervisor project that discovers and completes sites for coverage targets
(`research/targets/<id>/target.json`) and writes done sites to their collection's manifest.
See `research/README.md` and follow `research/GOALS.md` for direct agent coverage goals.

### Frontend (`web/`)

For shared UI components, theme tokens and Storybook, see [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md). Reuse the canonical controls and review the relevant stories before changing component styles.

For browser verification, deterministic fixtures, screenshot baselines and independent UI review, follow [docs/FRONTEND_VERIFICATION.md](docs/FRONTEND_VERIFICATION.md).

```bash
cd web
npm ci
npm run dev      # Start local development server
# In a separate terminal:
npm run typecheck
npm test
npm run build    # Build production bundle into web/dist/
```

## Contributions

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, validation and submission guidance.
