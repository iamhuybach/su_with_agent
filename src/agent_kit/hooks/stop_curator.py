"""Antigravity `Stop` Hook (`stop_curator.py`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from agent_kit.config.loader import load_config
from agent_kit.hooks.safety_guard import configure_utf8_stdio, resolve_hook_workspace
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import MemoryStore


def handle_stop(payload: dict[str, Any], global_home: Path | None = None) -> dict[str, Any]:
    if payload.get("continuationActive") is True or payload.get("fullyIdle") is False:
        return {"decision": "allow"}
    reason = str(payload.get("terminationReason") or "NO_TOOL_CALL")
    if reason not in {"NO_TOOL_CALL", ""}:
        return {"decision": "allow"}

    cwd = resolve_hook_workspace(payload)
    try:
        cfg = load_config(cwd)
        project_id = cfg.data["project"]["id"]
        mem_cfg = cfg.data.get("memory", {})
        req_approval = bool(mem_cfg.get("require_approval", True))
        min_occ = int(mem_cfg.get("skill_synthesis_min_occurrences", 2))
    except Exception:
        project_id = cwd.name.lower()
        req_approval = True
        min_occ = 2

    if not (cwd / "agent-kit.yaml").is_file() and not (cwd / ".ai").is_dir():
        return {"decision": "allow"}

    store = MemoryStore(cwd, project_id=project_id, global_home=global_home)
    curator = LearningCurator(
        store,
        require_approval=req_approval,
        skill_synthesis_min_occurrences=min_occ,
    )
    tpath_raw = str(payload.get("transcriptPath") or "").strip()
    tpath = Path(tpath_raw) if tpath_raw else None
    curator.mine_session_signals(
        last_user_input=str(payload.get("lastUserInput") or ""),
        transcript_path=tpath,
    )
    return {"decision": "allow"}


def main() -> int:
    configure_utf8_stdio()
    raw_in = sys.stdin.read()
    try:
        payload = json.loads(raw_in) if raw_in.strip() else {}
    except json.JSONDecodeError:
        payload = {}

    result = handle_stop(payload if isinstance(payload, dict) else {})
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
