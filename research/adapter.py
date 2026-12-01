"""Research Worker Supervisor entry point: see pipeline/chewing_distance/coverage/adapter.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

from chewing_distance.coverage.adapter import main  # noqa: E402

raise SystemExit(main())
