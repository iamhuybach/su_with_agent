"""Antigravity `PostToolUse` Passive Learning & Schema Validator Hook (`post_tool_capture.py`)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from agent_kit.hooks.safety_guard import configure_utf8_stdio, resolve_hook_workspace
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import MemoryStore

VERIFY_CMD_RE = re.compile(r"\b(ak\s+verify|pytest|ruff|sqlfluff|mvn|mvnw)\b", re.IGNORECASE)


def handle_post_tool(payload: dict[str, Any], global_home: Path | None = None) -> dict[str, Any]:
    cwd = resolve_hook_workspace(payload)
    if not (cwd / "agent-kit.yaml").is_file() and not (cwd / ".ai").is_dir() and global_home is None:
        return {}

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}
    error_text = str(payload.get("error") or "").strip()

    store = MemoryStore(cwd, project_id=cwd.name.lower(), global_home=global_home)
    curator = LearningCurator(store)

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        match = VERIFY_CMD_RE.search(cmd)
        if match:
            tool_sig = match.group(1).lower().replace(" ", "-")
            marker_file = cwd / ".ai" / ".tmp" / f"last_fail_{tool_sig}.json"
            if error_text:
                marker_file.parent.mkdir(parents=True, exist_ok=True)
                marker_file.write_text(
                    json.dumps({"signature": tool_sig, "command": cmd[:200], "error": error_text[:300]}),
                    encoding="utf-8",
                )
                curator.record_observation(
                    "verify_failure",
                    {"signature": tool_sig, "command": cmd[:200], "error": error_text[:300]},
                )
            elif marker_file.is_file():
                try:
                    prev = json.loads(marker_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    prev = {}
                marker_file.unlink(missing_ok=True)
                curator.record_observation(
                    "verify_recovery",
                    {
                        "signature": tool_sig,
                        "previous_error": prev.get("error", ""),
                        "resolution": f"Recovered `{tool_sig}` verification command `{cmd[:160]}`.",
                    },
                )

    return {}


def main() -> int:
    configure_utf8_stdio()
    raw_in = sys.stdin.read()
    try:
        payload = json.loads(raw_in) if raw_in.strip() else {}
    except json.JSONDecodeError:
        payload = {}

    out = handle_post_tool(payload if isinstance(payload, dict) else {})
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
