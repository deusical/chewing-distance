"""Direct entrypoint for `python pipeline/publish_r2.py` without requiring PYTHONPATH."""

from __future__ import annotations

import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

from chewing_distance.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["publish", *sys.argv[1:]]))
