"""
Research Worker Supervisor command adapter: one JSON request on stdin, one JSON reply on stdout.

`prepare` picks the next turn across all targets (read-only); `finish` checks the reply and
merges it. A reply that fails the checks gets one correction in the same conversation; the
cycles already corrected are remembered in `research/state/corrections.json`.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .target import PROJECT_ROOT, TARGETS_DIR, Target, load_targets, next_turn, now_s, read_json, write_json
from .turns import ReplyError, complete_prompt, discover_prompt, finish_complete, finish_discover, parse_reply

CORRECTIONS_PATH = PROJECT_ROOT / "research" / "state" / "corrections.json"


def prepare(target_id: str | None = None) -> dict[str, Any]:
    targets = load_targets()
    if target_id is not None:
        targets = [t for t in targets if t.id == target_id]
        if not targets:
            return {"status": "pause", "reason": f"unknown coverage target {target_id!r}"}
    kind, t, site_ids, wait = next_turn(targets, now_s())
    if t is None:
        return {"status": "idle", "reason": "every target is complete or saturated", "retryAfterSeconds": wait}
    context: dict[str, Any] = {"turn": kind, "target": t.id, "sites": site_ids}
    if kind == "discover":
        prompt = discover_prompt(t)
    else:
        prompt, extras = complete_prompt(t, site_ids)
        context["extras"] = extras
    return {"prompt": prompt, "context": context}


def _corrected(cycle: str) -> bool:
    return cycle in read_json(CORRECTIONS_PATH, [])


def _correct(cycle: str, prompt: str) -> dict[str, Any]:
    seen = [c for c in read_json(CORRECTIONS_PATH, []) if c != cycle][-199:]
    write_json(CORRECTIONS_PATH, [*seen, cycle])
    return {"status": "correct", "followUp": "repair", "prompt": prompt, "summary": "asked for a corrected reply"}


def finish(req: dict[str, Any]) -> dict[str, Any]:
    ctx, cycle = req.get("context") or {}, str(req.get("cycleId") or "")
    t = Target.load(TARGETS_DIR / ctx["target"])
    final = _corrected(cycle)
    try:
        reply = parse_reply(req.get("response") or "")
        if ctx["turn"] == "discover":
            return {"status": "complete", "summary": finish_discover(t, reply, now_s(), cycle)}
        result = finish_complete(t, ctx["sites"], reply, now_s(), final=final, extras=ctx.get("extras"))
    except ReplyError as exc:
        if final:
            return {"status": "pause", "reason": f"no usable reply after a correction: {exc}"}
        return _correct(cycle, f"{exc} Send the whole JSON object in a ```json code block.\n\n"
                        "End your reply with this exact final line:\nSIMPLE_AGENT_STATUS: NEXT")
    if isinstance(result, dict):
        return _correct(cycle, result["correct"])
    return {"status": "complete", "summary": result}


def handle(req: dict[str, Any]) -> dict[str, Any]:
    op = req.get("operation")
    if op == "prepare":
        reply = prepare(req.get("targetId"))
    elif op == "finish":
        reply = finish(req)
    else:
        reply = {"status": "pause", "reason": f"unsupported operation {op!r}"}
    return {"protocolVersion": 1, **reply}


def main() -> int:
    req = json.loads(sys.stdin.buffer.read().decode("utf-8"))  # never the console code page
    real_stdout, sys.stdout = sys.stdout, sys.stderr  # stdout carries only the reply
    try:
        reply = handle(req)
    finally:
        sys.stdout = real_stdout
    sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
