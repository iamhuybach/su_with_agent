"""Antigravity `SessionStart` Hook (`session_start.py`).

Injects strictly token-bounded personalization & project memory (<800 tokens total):
1. Global Operator Profile (`~/.agent-kit/USER.md`, <= 1,500 chars)
2. Project Semantic Memory (`.ai/memory/PROJECT_MEMORY.md`, <= 2,500 chars)
3. Active incomplete task brief (if any) & pending learning proposal count.

Emits strict Antigravity protojson `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

from agent_kit.config.loader import load_config
from agent_kit.hooks.safety_guard import configure_utf8_stdio, resolve_hook_workspace
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import DEFAULT_PROJECT_HEADER, DEFAULT_USER_HEADER, MemoryStore


def build_session_injection(cwd: Path, global_home: Path | None = None) -> dict[str, Any]:
    try:
        cfg = load_config(cwd)
        project_id = cfg.data["project"]["id"]
        mem_cfg = cfg.data.get("memory", {})
        u_cap = int(mem_cfg.get("user_max_chars", 1500))
        p_cap = int(mem_cfg.get("project_max_chars", 2500))
    except Exception:
        project_id = cwd.name.lower()
        u_cap, p_cap = 1500, 2500

    store = MemoryStore(
        cwd,
        project_id=project_id,
        global_home=global_home,
        user_max_chars=u_cap,
        project_max_chars=p_cap,
    )
    curator = LearningCurator(store)

    sections: list[str] = []
    user_mem = store.read_user_memory().strip()
    if user_mem and user_mem != DEFAULT_USER_HEADER.strip():
        sections.append(f"[Operator Profile]\n{user_mem}")

    proj_mem = store.read_project_memory().strip()
    if proj_mem and proj_mem != DEFAULT_PROJECT_HEADER.strip():
        sections.append(f"[Project Memory: {project_id}]\n{proj_mem}")

    active_guards = store.load_active_ephemeral_guards()
    if active_guards:
        guard_lines = [
            f"- [{g.get('id', 'guard')}] {g.get('title', '')}: {g.get('content', '')}".strip()
            for g in active_guards[:5]
        ]
        sections.append("[Active Ephemeral Guards]\n" + "\n".join(guard_lines))

    # Check active unfinished tasks
    tasks_dir = cwd / ".ai" / "tasks"
    if tasks_dir.is_dir():
        active: list[str] = []
        for tfile in sorted(tasks_dir.glob("*/task.yaml"), reverse=True)[:5]:
            try:
                tdata = yaml.safe_load(tfile.read_text(encoding="utf-8")) or {}
                tmeta = tdata.get("task", {})
                if tmeta.get("status") not in {"done", None}:
                    active.append(f"- `{tmeta.get('id')}` [{tmeta.get('status')}] ({tmeta.get('tier_label')})")
            except Exception:
                continue
        if active:
            sections.append("[Active Tasks]\n" + "\n".join(active[:3]))

    pending = curator.pending_proposals()
    if pending:
        sections.append(
            f"[Learning Queue] {len(pending)} pending memory/skill proposal(s) await review (`ak learn list`)."
        )

    if not sections:
        return {}

    combined = "[AgentKit Personalized Context]\n" + "\n\n".join(sections)
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": combined,
                }
            }
        ]
    }


def main() -> int:
    configure_utf8_stdio()
    raw_in = sys.stdin.read()
    try:
        payload = json.loads(raw_in) if raw_in.strip() else {}
    except json.JSONDecodeError:
        payload = {}

    ws = resolve_hook_workspace(payload if isinstance(payload, dict) else {})
    result = build_session_injection(ws)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
