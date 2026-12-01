# Contributing

Chewing Distance welcomes bug fixes, documentation improvements, data corrections and reproducible research.

## Local setup

Use Python 3.10 or newer and Node.js 22.12+ (Node 22 LTS). From the repository root:

```sh
python -m venv .venv
```

Activate the environment with `source .venv/bin/activate` on macOS/Linux or `.\.venv\Scripts\Activate.ps1` in PowerShell. Then:

```sh
python -m pip install --upgrade pip
python -m pip install -e .
python -m pytest tests -q
cd web
npm ci
npm run typecheck
npm test
npm run build
npm run build:storybook
```

The default tests use synthetic fixtures. Tests that need private source data or downloaded caches skip when those are absent. `npm run dev` runs the app against the published dataset; no credentials are needed. Storybook is available via `npm run storybook`.

No production credentials or private services are needed for these checks.

## Changes

- Use focused PRs and squash-merge after CI and review. Seek independent review for substantive changes. Production promotion is separate; see [release procedures](docs/RELEASING.md).

- Describe the problem and the expected behavior, with reproducible steps where possible.
- For a data correction, include the site ID, relevant source links, verified OpenStreetMap references or coordinates, and the specific fields being corrected. Keep unsupported attributes unknown.
- Keep changes focused. Add regression tests for code changes; for shared UI changes, inspect the relevant stories and actual application at desktop and mobile sizes, in light and dark themes.
- Use meaningful commit messages. Do not commit credentials, caches, private screenshots, or data of any kind: site lists, coordinates, metrics, research inventories or screenshots of real results. `tests/test_no_data_in_git.py` checks this in CI. Send data corrections as issues.

See [the developer guide](AGENTS.md), [data format](docs/DATA.md), [design system](docs/DESIGN_SYSTEM.md), and [coverage workflow](research/README.md).

## Data builds and publishing

Maintainers keep source data in a private R2 bucket. It lives at its usual ignored paths in a checkout:

```sh
npx wrangler login
chewing-distance data pull    # manifests, research targets, curated v2 bundles
chewing-distance data push    # save a new immutable snapshot
chewing-distance data pull --snapshot <id>    # restore an older one
```

`push` refuses if someone else pushed since your last pull, and `pull` refuses to overwrite unpushed edits. Every file is checksum-verified.

Source fetching and full ingestion may require significant disk space and network access. Use a small site subset first and keep generated data out of Git. A worktree can optionally reuse an existing pipeline cache by setting `CD_SHARED_PIPELINE_DIR` to the absolute path of that checkout's `pipeline` directory; otherwise ingestion and optional integration tests use only the current checkout. You can also pass explicit cache paths to `ingest-v3`.

Publishing is a maintainer operation, separate from contributing. Never upload a partial preview or replace an existing release without verifying every previously published site remains in the new index and its files exist. See [coverage build and validation](research/GOALS.md).

For vulnerability reports, follow [SECURITY.md](SECURITY.md). Original contributions are subject to the applicable [software](LICENSE) and [data](DATA_LICENSE.md) licenses.
