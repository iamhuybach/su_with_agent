from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from agent_kit.config.loader import load_config
from agent_kit.hooks.safety_guard import configure_utf8_stdio, resolve_hook_workspace
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import MemoryStore

VERIFY_CMD_RE = re.compile(
    r"\b(ak\s+verify|agent_kit\s+verify|pytest|ruff|sqlfluff|mvn|mvnw|check_invariants)\b",
    re.IGNORECASE,
)
EXIT_CODE_RE = re.compile(r"Command exited with code\s+([1-9]\d*)", re.IGNORECASE)
ERROR_LINE_RE = re.compile(
    r"(?:AssertionError|SyntaxError|UnicodeDecodeError|ModuleNotFoundError|ImportError|"
    r"FAILED\s+\S+|\[FAIL\]|\[ERROR\]|ERROR:|L:\s*\d+\s*\|\s*P:\s*\d+|E\d{3,4}\s)",
)


def _extract_output_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("output", "stdout", "stderr", "result", "toolResult", "response"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)
        elif isinstance(val, dict):
            for sub in ("output", "stdout", "stderr", "text", "error", "message"):
                sval = val.get(sub)
                if isinstance(sval, str) and sval.strip():
                    parts.append(sval)
    return "\n".join(parts)


def _extract_exit_code(payload: dict[str, Any], output_text: str) -> int | None:
    for container in (payload, payload.get("result"), payload.get("toolResult")):
        if isinstance(container, dict):
            for key in ("exitCode", "exit_code", "returncode", "returnCode"):
                raw = container.get(key)
                if isinstance(raw, int):
                    return raw
    match = EXIT_CODE_RE.search(output_text)
    if match:
        return int(match.group(1))
    return None


def _summarize_failure(error_text: str, output_text: str, exit_code: int | None) -> str:
    if error_text:
        return error_text[:300]
    for line in output_text.splitlines():
        stripped = line.strip()
        if stripped and ERROR_LINE_RE.search(stripped):
            return stripped[:300]
    if exit_code is not None and exit_code != 0:
        tail = [ln.strip() for ln in output_text.splitlines() if ln.strip()]
        snippet = tail[-1][:240] if tail else ""
        return f"exit={exit_code} {snippet}".strip()[:300]
    return ""


def _capture_git_changed_files(cwd: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v1"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    files: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) > 3:
            rel = line[3:].strip().split(" -> ")[-1].replace("\\", "/")
            if rel:
                files.append(rel)
    return sorted(set(files))[:12]


def _resolve_project_id(cwd: Path) -> str:
    try:
        cfg = load_config(cwd)
        return str(cfg.data["project"]["id"])
    except Exception:
        return cwd.name.lower()


def handle_post_tool(payload: dict[str, Any], global_home: Path | None = None) -> dict[str, Any]:
    cwd = resolve_hook_workspace(payload)
    if not (cwd / "agent-kit.yaml").is_file() and not (cwd / ".ai").is_dir() and global_home is None:
        return {}

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}
    error_text = str(payload.get("error") or "").strip()
    output_text = _extract_output_text(payload)
    exit_code = _extract_exit_code(payload, output_text)
    failure_summary = _summarize_failure(error_text, output_text, exit_code)

    store = MemoryStore(cwd, project_id=_resolve_project_id(cwd), global_home=global_home)
    curator = LearningCurator(store)

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        match = VERIFY_CMD_RE.search(cmd)
        if match:
            tool_sig = match.group(1).lower().replace(" ", "-")
            marker_file = cwd / ".ai" / ".tmp" / f"last_fail_{tool_sig}.json"
            failed = bool(error_text) or (exit_code is not None and exit_code != 0)
            if failed:
                marker_file.parent.mkdir(parents=True, exist_ok=True)
                marker_payload = {
                    "signature": tool_sig,
                    "command": cmd[:200],
                    "error": failure_summary or "command failed",
                    "changed_files": _capture_git_changed_files(cwd),
                }
                marker_file.write_text(
                    json.dumps(marker_payload, ensure_ascii=False),
                    encoding="utf-8",
                )
                curator.record_observation("verify_failure", marker_payload)
            elif marker_file.is_file():
                try:
                    prev = json.loads(marker_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    prev = {}
                marker_file.unlink(missing_ok=True)
                changed_now = _capture_git_changed_files(cwd)
                touched_hint = ", ".join(changed_now[:5]) if changed_now else "no git diff"
                curator.record_observation(
                    "verify_recovery",
                    {
                        "signature": tool_sig,
                        "previous_error": prev.get("error", ""),
                        "previous_command": prev.get("command", ""),
                        "changed_files": changed_now,
                        "resolution": (
                            f"Recovered `{tool_sig}` after `{str(prev.get('error', ''))[:120]}` "
                            f"via `{cmd[:120]}` (files: {touched_hint})."
                        ),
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
