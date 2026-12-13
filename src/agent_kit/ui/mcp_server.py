"""Native Antigravity MCP App Stdio Server (`ak mcp-app` / `plugins/ak-mission-control`).

Implements Model Context Protocol (`2025-03-26`) + MCP Apps (`SEP-1865`, `ui://`) in pure Python stdlib:
- Exposes ONE tiny model+app tool (`open_mission_control`) declaring `aux_pane` and `global` entrypoints
  so Antigravity renders Mission Control natively in the Side Pane "+" menu and Left Sidebar.
- Exposes FIVE app-only tools (`visibility: ["app"]`) for interactive state refresh, FTS5 search,
  and 1-click learning Approve / Reject / Rollback — consuming **0 tokens** in the LLM's tool prompt!
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from agent_kit import __version__
from agent_kit.config.loader import load_config
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import MemoryStore
from agent_kit.telemetry.events import collect_dashboard_state, emit_event
from agent_kit.ui.app_template import MISSION_CONTROL_HTML

APP_URI = "ui://ak-mission-control/dashboard.html"


def _resolve_repo(args: dict[str, Any]) -> Path:
    raw = str(args.get("repo_root") or os.environ.get("AK_DEFAULT_REPO") or ".").strip()
    p = Path(raw).expanduser().resolve()
    return p if p.is_dir() else Path.cwd().resolve()


def _curator_for(repo: Path) -> tuple[MemoryStore, LearningCurator]:
    try:
        cfg = load_config(repo)
        pid = cfg.data["project"]["id"]
        mcfg = cfg.data.get("memory", {})
        store = MemoryStore(
            repo,
            project_id=pid,
            user_max_chars=int(mcfg.get("user_max_chars", 1500)),
            project_max_chars=int(mcfg.get("project_max_chars", 2500)),
        )
        cur = LearningCurator(
            store,
            require_approval=bool(mcfg.get("require_approval", True)),
            skill_synthesis_min_occurrences=int(mcfg.get("skill_synthesis_min_occurrences", 2)),
        )
        return store, cur
    except Exception:
        store = MemoryStore(repo, project_id=repo.name.lower())
        return store, LearningCurator(store)


def tool_definitions() -> list[dict[str, Any]]:
    app_only_meta = {"ui": {"visibility": ["app"]}}
    return [
        {
            "name": "open_mission_control",
            "title": "Agent Kit Mission Control",
            "description": "Open the interactive Agent Kit Mission Control 3-Tier workflow DAG, review gate inspector, and learning hub.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string", "description": "Optional repository path"},
                    "task_id": {"type": "string", "description": "Optional task ID to focus"},
                },
            },
            "_meta": {
                "ui": {"resourceUri": APP_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Agent Kit Mission Control"},
                        {"type": "global", "title": "Agent Kit Mission Control"},
                    ]
                },
            },
        },
        {
            "name": "ak_app_get_state",
            "description": "App-only: fetch current Mission Control dashboard snapshot.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                    "task_id": {"type": "string"},
                },
            },
            "_meta": app_only_meta,
        },
        {
            "name": "ak_app_search_memory",
            "description": "App-only: search SQLite FTS5 episodic memory vault.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["query"],
            },
            "_meta": app_only_meta,
        },
        {
            "name": "ak_app_approve_proposal",
            "description": "App-only: approve one or all staged self-learning proposals.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                    "proposal_id": {"type": "string"},
                    "approve_all": {"type": "boolean"},
                },
            },
            "_meta": app_only_meta,
        },
        {
            "name": "ak_app_reject_proposal",
            "description": "App-only: reject a staged self-learning proposal.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                    "proposal_id": {"type": "string"},
                },
                "required": ["proposal_id"],
            },
            "_meta": app_only_meta,
        },
        {
            "name": "ak_app_rollback_memory",
            "description": "App-only: rollback USER.md and PROJECT_MEMORY.md to latest snapshot.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_root": {"type": "string"},
                },
            },
            "_meta": app_only_meta,
        },
    ]


def execute_mcp_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    repo = _resolve_repo(arguments)
    task_id = str(arguments.get("task_id") or "").strip() or None

    if name in {"open_mission_control", "ak_app_get_state"}:
        snap = collect_dashboard_state(repo, selected_task_id=task_id)
        summary_txt = (
            f"Mission Control opened for project `{snap['project']['name']}` "
            f"({len(snap['tasks'])} task(s), {len(snap['learning']['pending_proposals'])} pending learning proposal(s))."
        )
        return {
            "content": [{"type": "text", "text": summary_txt}],
            "structuredContent": snap,
        }

    store, curator = _curator_for(repo)

    if name == "ak_app_search_memory":
        hits = [
            {
                "episode_id": h.episode_id,
                "project_id": h.project_id,
                "category": h.category,
                "title": h.title,
                "content": h.content,
            }
            for h in store.search_episodes(str(arguments.get("query", "")))
        ]
        return {
            "content": [{"type": "text", "text": f"Found {len(hits)} episode(s)."}],
            "structuredContent": {"hits": hits},
        }

    if name == "ak_app_approve_proposal":
        pid = str(arguments.get("proposal_id") or "").strip() or None
        all_flag = bool(arguments.get("approve_all", False))
        approved = curator.approve(pid, approve_all=all_flag)
        emit_event(repo, event_type="learning_approved", status="pass", details={"approved": approved})
        snap = collect_dashboard_state(repo, selected_task_id=task_id)
        return {
            "content": [{"type": "text", "text": f"Approved {approved}"}],
            "structuredContent": snap,
        }

    if name == "ak_app_reject_proposal":
        pid = str(arguments["proposal_id"])
        curator.reject(pid)
        emit_event(repo, event_type="learning_rejected", status="info", details={"rejected": pid})
        snap = collect_dashboard_state(repo, selected_task_id=task_id)
        return {
            "content": [{"type": "text", "text": f"Rejected {pid}"}],
            "structuredContent": snap,
        }

    if name == "ak_app_rollback_memory":
        restored = store.rollback()
        emit_event(repo, event_type="learning_rollback", status="pass", details={"snapshot": restored})
        snap = collect_dashboard_state(repo, selected_task_id=task_id)
        return {
            "content": [{"type": "text", "text": f"Rolled back to {restored}"}],
            "structuredContent": snap,
        }

    raise ValueError(f"Unknown MCP tool: {name!r}")


SUPPORTED_MCP_VERSIONS = {"2025-03-26", "2025-06-18", "2025-11-25"}
KNOWN_TOOL_NAMES = {
    "open_mission_control",
    "ak_app_get_state",
    "ak_app_search_memory",
    "ak_app_approve_proposal",
    "ak_app_reject_proposal",
    "ak_app_rollback_memory",
}


def handle_jsonrpc_message(msg: Any) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request/notification and return response dict (or None for notifications)."""
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
        }
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if req_id is None:
        return None

    try:
        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or "2025-03-26")
            negotiated = client_ver if client_ver in SUPPORTED_MCP_VERSIONS else "2025-03-26"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "extensions": {
                            "io.modelcontextprotocol/ui": {
                                "mimeTypes": ["text/html;profile=mcp-app"]
                            }
                        },
                    },
                    "serverInfo": {
                        "name": "ak-mission-control",
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tool_definitions()}}

        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Agent Kit Mission Control",
                            "description": "Interactive 3-Tier Workflow DAG, Test/Review Gate Inspector, and Learning Hub",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            }

        if method == "resources/read":
            uri = params.get("uri")
            if uri != APP_URI:
                raise ValueError(f"Unknown resource URI: {uri!r}")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": APP_URI,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": MISSION_CONTROL_HTML,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            }

        if method == "tools/call":
            tname = str(params.get("name") or "")
            if tname not in KNOWN_TOOL_NAMES:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {tname!r}"},
                }
            targs = params.get("arguments") or {}
            try:
                res = execute_mcp_tool(tname, targs if isinstance(targs, dict) else {})
            except Exception as tool_exc:
                res = {
                    "content": [{"type": "text", "text": f"Error: {tool_exc}"}],
                    "isError": True,
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": res}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": str(exc)},
        }


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            msg = json.loads(stripped)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
