"""
A coverage target: what to cover (`target.json`), every site seen so far (`inventory.json`)
and the discovery rounds tried (`rounds.json`), in one folder. `next_turn` picks the next
research turn across all targets.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
TARGETS_DIR = PROJECT_ROOT / "research" / "targets"
MANIFESTS_DIR = PROJECT_ROOT / "pipeline" / "manifests"

TODO, NEEDS_REVIEW, DONE, EXCLUDED = "todo", "needs_review", "done", "excluded"
STATUSES = (TODO, NEEDS_REVIEW, DONE, EXCLUDED)

COMPLETE_BATCH = 8  # sites per complete turn
REVISIT_S = 14 * 86400  # a saturated target is discovered again after this


def now_s() -> int:
    return int(time.time())


def slug(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", folded.lower()).strip("_")[:60] or "site"


def read_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def write_json(path: Path, obj: Any) -> None:
    """Atomic write, so an interrupted finish never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


@dataclass
class Target:
    dir: Path
    spec: dict[str, Any]
    sites: dict[str, dict[str, Any]] = field(default_factory=dict)
    rounds: list[dict[str, Any]] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.spec["id"]

    @property
    def collection(self) -> str:
        return self.spec["collection"]["id"]

    @property
    def manifest_path(self) -> Path:
        return MANIFESTS_DIR / f"sites_manifest_{self.collection}.json"

    @classmethod
    def load(cls, folder: Path) -> Target:
        spec = read_json(folder / "target.json", None)
        if not spec:
            raise FileNotFoundError(folder / "target.json")
        spec.setdefault("id", folder.name)
        if spec.get("mode") not in ("finite", "open"):
            raise ValueError(f"{folder}: mode must be 'finite' or 'open'")
        t = cls(
            dir=folder,
            spec=spec,
            sites=read_json(folder / "inventory.json", {}).get("sites", {}),
            rounds=read_json(folder / "rounds.json", {}).get("rounds", []),
        )
        # Sites already in the collection's manifest (written by hand or by earlier turns) are done.
        for row in read_json(t.manifest_path, []):
            if row.get("id") and row["id"] not in t.sites:
                t.sites[row["id"]] = {
                    "id": row["id"],
                    "name": row.get("name", row["id"]),
                    "status": DONE,
                    "city": row.get("city"),
                    "region": row.get("state"),
                    "lat": row.get("lat"),
                    "lon": row.get("lon"),
                    "updated_at": 0,
                }
        return t

    def save(self) -> None:
        write_json(self.dir / "inventory.json", {"sites": self.sites})
        write_json(self.dir / "rounds.json", {"rounds": self.rounds})

    # --- turn selection -------------------------------------------------------------------------

    def complete_batch(self) -> list[str]:
        """Sites to complete next. needs_review sites wait for a person; retrying them repeats the answer."""
        return [s["id"] for s in self.sites.values() if s["status"] == TODO][:COMPLETE_BATCH]

    def saturated(self) -> bool:
        """A discover round that found nothing new ends discovery until the revisit."""
        return bool(self.rounds) and self.rounds[-1]["new"] == 0

    def discover_due_at(self) -> int:
        """When the next discover turn is due (0 = now)."""
        if not self.saturated():
            return 0
        return self.rounds[-1]["at"] + REVISIT_S

    def last_turn_at(self) -> int:
        """When this target last had a turn of either kind."""
        return max([r["at"] for r in self.rounds] + [s.get("updated_at") or 0 for s in self.sites.values()], default=0)

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUSES}
        for s in self.sites.values():
            out[s["status"]] += 1
        return out

    def new_site_id(self, name: str, city: str | None, taken: set[str]) -> str:
        base = slug(name)
        for cand in (base, f"{base}_{slug(city)}" if city else None):
            if cand and cand not in taken and cand not in self.sites:
                return cand
        n = 2
        while f"{base}_{n}" in taken or f"{base}_{n}" in self.sites:
            n += 1
        return f"{base}_{n}"


def load_targets(targets_dir: Path = TARGETS_DIR) -> list[Target]:
    if not targets_dir.is_dir():
        return []
    return [Target.load(d) for d in sorted(targets_dir.iterdir()) if (d / "target.json").is_file()]


def next_turn(targets: list[Target], now: int) -> tuple[str, Target | None, list[str], int]:
    """
    `(kind, target, site_ids, wait_s)`. Targets take turns: the one with work that waited longest
    goes next, so an open-ended target never blocks the others. Within a target, pending sites are
    completed before discovering more; with no work anywhere, idle until the earliest revisit.
    """
    for t in sorted(targets, key=lambda t: t.last_turn_at()):
        if batch := t.complete_batch():
            return "complete", t, batch, 0
        if t.discover_due_at() <= now:
            return "discover", t, [], 0
    wait = min(t.discover_due_at() for t in targets) - now if targets else 86400
    return "idle", None, [], max(60, min(86400, wait))
