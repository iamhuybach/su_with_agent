"""Unified `PreToolUse` Safety Firewall (`safety_guard.py`).

Hardened against shell wrappers (`git.exe`, `/usr/bin/git`, `"git"`, `env`, `powershell -c`, `$(...)`, backticks),
PowerShell/cmd/POSIX recursive delete aliases (`rm -f -r`, `ri -rec`, `rd/s`, `del/s`),
all Antigravity & Claude file-mutation tools (`write_file`, `edit_file`, `write_to_file`,
`replace_file_content`, `multi_replace_file_content`, `NotebookEdit`), `workspacePaths` resolution,
UTF-8 Windows pipe encoding, and fail-closed malformed stdin handling.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

GIT_BIN = r"(?:^|[\s\"'(/\\])git(?:\.exe)?[\"']?(?:\s+(?:-[Cc]\s*(?:\"[^\"]+\"|'[^']+'|\S+)|--(?:git-dir|work-tree)(?:=|\s+)(?:\"[^\"]+\"|'[^']+'|\S+)|--?[\w-]+(?:=\S+)?))*\s+"

LOCKED_COMMAND_DENY_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(GIT_BIN + r"push\b", re.IGNORECASE), "git push is reserved strictly for the human operator"),
    (re.compile(GIT_BIN + r"reset\b", re.IGNORECASE), "git reset is prohibited for agents"),
    (re.compile(GIT_BIN + r"rebase\b", re.IGNORECASE), "git rebase is prohibited for agents"),
    (re.compile(GIT_BIN + r"commit\b[^\n;|&]*--amend\b", re.IGNORECASE), "git commit --amend rewrites history"),
    (re.compile(GIT_BIN + r"filter-branch\b", re.IGNORECASE), "git history rewrite is prohibited"),
    (re.compile(GIT_BIN + r"clean\b", re.IGNORECASE), "git clean deletes untracked files"),
    (
        re.compile(
            r"\b(?:rm|ri|remove-item|erase)(?:\.exe)?\b[^\n;|&]*(?:\s-(?:[fFiIvVdD]*[rR][fFiIvVdDrR]*|r(?:ec(?:urse)?)?)\b|\s--recursive\b)",
            re.IGNORECASE,
        ),
        "recursive file delete is prohibited",
    ),
    (
        re.compile(r"\b(?:rmdir|rd|del)(?:\.exe)?\b[^\n;|&]*(?:(?:\s|/)[sS]\b|\s-[A-Za-z]*[rR])", re.IGNORECASE),
        "recursive directory delete is prohibited",
    ),
    (
        re.compile(r"\bshutil\.rmtree\s*\(", re.IGNORECASE),
        "inline shutil.rmtree recursive delete is prohibited",
    ),
)

SHELL_SPLIT_RE = re.compile(r"&&|\|\||;|\||\n|\$\(|`")


def configure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def resolve_hook_workspace(payload: dict[str, Any]) -> Path:
    cwd_raw = str(payload.get("cwd") or "").strip()
    if cwd_raw:
        return Path(cwd_raw).resolve()
    ws_list = payload.get("workspacePaths") or []
    if isinstance(ws_list, list) and ws_list:
        return Path(str(ws_list[0])).resolve()
    return Path.cwd().resolve()


def _load_safety_settings(cwd: Path) -> tuple[list[Path], list[tuple[re.Pattern[str], str]]]:
    protected: list[Path] = []
    extra_rules: list[tuple[re.Pattern[str], str]] = []
    try:
        from agent_kit.config.loader import load_config

        cfg = load_config(cwd)
        safety = cfg.data.get("safety", {})
        for raw_p in safety.get("protected_read_only_paths", []):
            protected.append(Path(raw_p).expanduser().resolve())
        for item in safety.get("extra_denied_command_patterns", []):
            extra_rules.append((re.compile(item["pattern"], re.IGNORECASE), str(item["reason"])))
    except Exception:
        pass
    return protected, extra_rules


def check_command_violation(
    command: str,
    extra_rules: list[tuple[re.Pattern[str], str]] | None = None,
) -> str | None:
    if not command.strip():
        return None
    rules = list(LOCKED_COMMAND_DENY_RULES) + list(extra_rules or [])
    # Check both full command string (catching nested `powershell -c "git push"`) and split segments
    candidates = [command, *SHELL_SPLIT_RE.split(command)]
    for segment in candidates:
        cleaned = segment.strip().lstrip("({&").strip()
        if not cleaned:
            continue
        for pattern, reason in rules:
            if pattern.search(cleaned):
                return f"{reason}: `{cleaned[:120]}`"
    return None


def check_protected_path_violation(
    target_path_str: str,
    protected_roots: list[Path],
    cwd: Path,
) -> str | None:
    if not target_path_str or not protected_roots:
        return None
    candidate = Path(target_path_str)
    candidate = (cwd / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()

    for root in protected_roots:
        if candidate.is_relative_to(root):
            return f"Write blocked: `{candidate}` is inside protected read-only path `{root}`."
    return None


WRITE_OPERATOR_RE = re.compile(
    r"(?:>>?|\b(?:rm|del|erase|move|mv|cp|copy|tee|touch|truncate|set-content|out-file|add-content|new-item|remove-item|ni|sc|ac|ri|mi|cpi)\b)",
    re.IGNORECASE,
)


def evaluate_payload(payload: dict[str, Any], runtime: str) -> str | None:
    cwd = resolve_hook_workspace(payload)
    protected_roots, extra_rules = _load_safety_settings(cwd)

    command = ""
    target_path = ""

    if runtime == "antigravity":
        tool_call = payload.get("toolCall") or {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") or {}
        if tool_name == "run_command":
            command = str(args.get("CommandLine") or "")
        elif tool_name in {
            "write_file",
            "edit_file",
            "write_to_file",
            "replace_file_content",
            "multi_replace_file_content",
        }:
            target_path = str(args.get("Path") or args.get("TargetFile") or "")
    elif runtime in {"claude", "codex"}:
        tool_input = payload.get("tool_input") or {}
        command = str(tool_input.get("command") or "")
        target_path = str(
            tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        )
    elif runtime == "cursor":
        command = str(payload.get("command") or "")
        target_path = str(payload.get("file_path") or payload.get("filePath") or "")

    if target_path:
        p_err = check_protected_path_violation(target_path, protected_roots, cwd)
        if p_err:
            return p_err

    if command:
        c_err = check_command_violation(command, extra_rules)
        if c_err:
            return c_err

        if protected_roots and WRITE_OPERATOR_RE.search(command):
            cmd_norm = command.replace("\\", "/").lower()
            for root in protected_roots:
                if root.as_posix().lower() in cmd_norm:
                    return f"Command blocked: potential write affecting protected read-only path `{root}`."
            # Also resolve quoted or bare relative tokens containing `..` or `/`
            for tok in re.findall(r'"([^"]+)"|\'([^\']+)\'|(\S+)', command):
                raw_tok = tok[0] or tok[1] or tok[2]
                if "/" in raw_tok or "\\" in raw_tok or ".." in raw_tok:
                    try:
                        resolved_tok = (cwd / raw_tok).resolve()
                        for root in protected_roots:
                            if resolved_tok.is_relative_to(root):
                                return f"Command blocked: relative path `{raw_tok}` resolves inside protected path `{root}`."
                    except OSError:
                        continue

    return None


def _emit_decision(runtime: str, violation: str | None) -> int:
    if runtime == "antigravity":
        if violation:
            print(json.dumps({"decision": "deny", "reason": f"[AgentKit SafetyGuard] {violation}"}))
        else:
            print(json.dumps({"decision": "allow"}))
        return 0
    if runtime == "codex":
        if violation:
            print(
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": f"[AgentKit SafetyGuard] {violation}",
                        }
                    }
                )
            )
        return 0
    if runtime == "cursor":
        if violation:
            print(
                json.dumps(
                    {
                        "permission": "deny",
                        "userMessage": f"[AgentKit SafetyGuard] {violation}",
                        "agentMessage": f"Denied ({violation}). Ask the user to run destructive Git/delete commands.",
                    }
                )
            )
        else:
            print(json.dumps({"permission": "allow"}))
        return 0
    if violation:
        print(f"[AgentKit SafetyGuard] {violation}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Agent Kit PreToolUse Safety Firewall")
    parser.add_argument(
        "--runtime",
        choices=("antigravity", "claude", "codex", "cursor"),
        default="antigravity",
    )
    args = parser.parse_args(argv)

    raw_in = sys.stdin.read()
    if raw_in.strip():
        try:
            payload = json.loads(raw_in)
            if not isinstance(payload, dict):
                return _emit_decision(args.runtime, "Malformed PreToolUse JSON payload (fail-closed).")
        except json.JSONDecodeError:
            return _emit_decision(args.runtime, "Invalid PreToolUse JSON on stdin (fail-closed).")
    else:
        payload = {}

    violation = evaluate_payload(payload, args.runtime)
    if violation:
        try:
            from agent_kit.telemetry.events import emit_event

            cwd = resolve_hook_workspace(payload)
            if (cwd / "agent-kit.yaml").is_file() or (cwd / ".ai").is_dir():
                emit_event(
                    cwd,
                    event_type="hook_blocked",
                    actor=f"safety_guard:{args.runtime}",
                    status="blocked",
                    details={"reason": violation[:240]},
                )
        except Exception:
            pass

    return _emit_decision(args.runtime, violation)


if __name__ == "__main__":
    sys.exit(main())
