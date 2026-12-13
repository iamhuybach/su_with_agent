"""Cross-Model Headless Transports (Claude Code Opus/Fable & Antigravity CLI) with Immutability Guards.

Key architectural upgrades over legacy `agent_runner.py`:
1. Dynamic Model Aliases (`architect_standard` -> Opus for Tier 1, `architect_complex` -> Fable for Tier 2,
   `adversarial_gate` -> Fable cross-model risk review of Gemini-written code).
2. Zero `FILE:` / `END_FILE` `materialize` bloat: Spec schema enforces concise contracts, invariants,
   failure modes, and surgical edit-anchor tables (<= 8,000 chars).
3. Content-hash repository snapshot guard (`capture_repo_snapshot` / `assert_repo_immutable`) prevents
   silent edits even on already-dirty working trees.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_kit.config.loader import LoadedConfig, ResolvedModel


class TransportError(RuntimeError):
    """Raised when an external headless gate fails, mutates files, or violates schema/model policy."""


@dataclass(frozen=True)
class SpecGateResult:
    verdict: str  # "PASS" or "EVIDENCE_REQUIRED"
    spec_markdown: str
    model_used: str
    effort_used: str
    executable: Path


@dataclass(frozen=True)
class RiskGateResult:
    verdict: str  # "PASS", "FIX_REQUIRED", "EVIDENCE_REQUIRED", "USER_DECISION"
    findings: tuple[dict[str, str], ...]
    report_markdown: str
    file_hashes: dict[str, str]
    model_used: str
    effort_used: str
    executable: Path


def _natural_version_key(path: Path) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", path.as_posix()))


@functools.lru_cache(maxsize=8)
def _cached_ide_extension_binary(kind: str) -> Path | None:
    home = Path.home()
    if kind == "agy":
        for name in ("agy.exe", "agy"):
            p = home / ".gemini" / "bin" / name
            if p.is_file():
                return p.resolve()
        return None
    if kind == "claude":
        ext_roots = [home / ".cursor" / "extensions", home / ".vscode" / "extensions"]
        patterns = [
            "anthropic.claude-code-*/resources/native-binary/claude.exe",
            "anthropic.claude-code-*/resources/native-binary/claude",
        ]
        found = [
            p
            for root in ext_roots
            if root.is_dir()
            for pat in patterns
            for p in root.glob(pat)
            if p.is_file()
        ]
        if found:
            return sorted(found, key=_natural_version_key, reverse=True)[0].resolve()
    return None


def discover_cli_binary(kind: str, environment: dict[str, str] | None = None) -> Path:
    """Discover `claude` or `agy` across env vars, PATH, `~/.gemini/bin`, and IDE extension bundles."""
    env = os.environ if environment is None else environment
    env_map = {
        "claude": ("AK_CLAUDE_EXE", "claude"),
        "agy": ("AK_AGY_EXE", "agy"),
    }
    if kind not in env_map:
        raise ValueError(f"Unsupported CLI binary kind: {kind!r}")

    env_var, cmd_name = env_map[kind]
    explicit = env.get(env_var, "").strip()
    if explicit:
        candidate = Path(os.path.expandvars(explicit)).expanduser().resolve()
        if not candidate.is_file():
            raise TransportError(f"{env_var} points to non-existent file: {candidate}")
        return candidate

    on_path = shutil.which(cmd_name, path=env.get("PATH"))
    if on_path:
        return Path(on_path).resolve()

    cached = _cached_ide_extension_binary(kind)
    if cached is not None:
        return cached

    raise TransportError(
        f"Cannot locate `{cmd_name}` CLI. Set `{env_var}` or add `{cmd_name}` to PATH."
    )


def capture_repo_snapshot(repo_root: Path) -> dict[str, str]:
    """Capture a SHA-256 content snapshot of working-tree files, HEAD, and index."""
    snap: dict[str, str] = {}
    head_proc = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode == 0:
        snap["__git_head__"] = head_proc.stdout.strip()
    git_index = repo_root / ".git" / "index"
    if git_index.is_file():
        snap["__git_index__"] = hashlib.sha256(git_index.read_bytes()).hexdigest()

    proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0:
        entries = proc.stdout.split(b"\0")
        idx = 0
        while idx < len(entries):
            entry = entries[idx]
            idx += 1
            if len(entry) <= 3:
                continue
            status_xy = entry[:2].decode("ascii", errors="replace")
            rel = entry[3:].decode("utf-8", errors="replace").replace("\\", "/")
            if "R" in status_xy or "C" in status_xy:
                idx += 1
            if rel.startswith(".ai/.tmp/"):
                continue
            fpath = repo_root / rel
            snap[rel] = hashlib.sha256(fpath.read_bytes()).hexdigest() if fpath.is_file() else "<deleted>"
        return snap

    # Non-git fallback for unit tests / scratch sandboxes
    for p in repo_root.rglob("*"):
        if p.is_file():
            rel = p.relative_to(repo_root).as_posix()
            if not rel.startswith((".git/", ".ai/.tmp/")):
                snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


def assert_repo_immutable(repo_root: Path, before: dict[str, str], label: str) -> None:
    """Fail immediately if a read-only gate modified, created, or deleted any repository file."""
    after = capture_repo_snapshot(repo_root)
    if after != before:
        changed = sorted(set(before) ^ set(after)) + sorted(
            k for k in set(before) & set(after) if before[k] != after[k]
        )
        raise TransportError(
            f"{label} violated read-only immutability! Unexpected file changes: {changed}"
        )


def compute_file_hashes(repo_root: Path, rel_files: list[str]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for rel in rel_files:
        p = repo_root / rel
        if p.is_file():
            hashes[rel.replace("\\", "/")] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def spec_output_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["PASS", "EVIDENCE_REQUIRED"]},
            "invariants": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "contracts_and_boundaries": {"type": "string", "minLength": 80, "maxLength": 6000},
            "failure_and_recovery": {"type": "string", "minLength": 40, "maxLength": 4000},
            "edit_anchors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string"},
                        "anchor": {"type": "string"},
                        "intent": {"type": "string"},
                        "done_when": {"type": "string"},
                    },
                    "required": ["file", "anchor", "intent", "done_when"],
                    "additionalProperties": False,
                },
            },
            "missing_evidence_probes": {"type": "array", "items": {"type": "string"}},
        },
        "required": [
            "verdict",
            "invariants",
            "contracts_and_boundaries",
            "failure_and_recovery",
            "edit_anchors",
            "missing_evidence_probes",
        ],
        "additionalProperties": False,
    }


def risk_gate_output_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "verdict": {
                "type": "string",
                "enum": ["PASS", "FIX_REQUIRED", "EVIDENCE_REQUIRED", "USER_DECISION"],
            },
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "minLength": 2},
                        "severity": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
                        "file": {"type": "string"},
                        "summary": {"type": "string", "minLength": 10},
                    },
                    "required": ["id", "severity", "file", "summary"],
                    "additionalProperties": False,
                },
            },
            "report_markdown": {"type": "string", "minLength": 40},
        },
        "required": ["verdict", "findings", "report_markdown"],
        "additionalProperties": False,
    }


def build_headless_command(
    resolved: ResolvedModel,
    executable: Path,
    schema: dict[str, Any],
    *,
    timeout_seconds: int = 1200,
) -> list[str]:
    """Build exact headless CLI argv for `claude_headless` or `antigravity_headless`."""
    schema_str = json.dumps(schema, separators=(",", ":"))
    if resolved.transport == "claude_headless":
        return [
            str(executable),
            "-p",
            "--model",
            resolved.model,
            "--effort",
            resolved.effort,
            "--output-format",
            "json",
            "--json-schema",
            schema_str,
            "--max-turns",
            "50",
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--tools",
            "Read,Glob,Grep",
            "--safe-mode",
            "--setting-sources",
            "user",
            "--no-session-persistence",
        ]
    if resolved.transport == "antigravity_headless":
        return [
            str(executable),
            "-p",
            "--model",
            resolved.model,
            "--effort",
            resolved.effort,
            "--mode",
            "plan",
            "--sandbox",
            "--print-timeout",
            str(timeout_seconds),
            "--output-format",
            "json",
            "--json-schema",
            schema_str,
        ]
    raise TransportError(f"Transport {resolved.transport!r} is not a headless CLI transport.")


def parse_headless_json(raw_stdout: str) -> dict[str, Any]:
    """Unwrap structured JSON output from Claude Code (`structured_output`/`result`) or `agy -p`."""
    text = raw_stdout.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, count=1, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text, count=1)
    try:
        outer = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TransportError(f"Headless CLI returned malformed JSON: {exc}") from exc

    if not isinstance(outer, dict):
        raise TransportError("Headless CLI JSON envelope must be an object.")
    if outer.get("is_error") is True or outer.get("status") == "error":
        raise TransportError(f"Headless CLI reported error: {outer.get('error') or outer.get('result')}")

    for key in ("structured_output", "result", "response"):
        val = outer.get(key)
        if isinstance(val, dict):
            return val
        if isinstance(val, str) and val.strip().startswith("{"):
            return json.loads(val)

    return outer


def compose_spec_markdown(payload: dict[str, Any], resolved: ResolvedModel, tier: int) -> str:
    """Render a crisp, high-signal English Contract & Invariant Spec (zero `FILE:` dump blocks)."""
    if "FILE:" in payload.get("contracts_and_boundaries", "") and "END_FILE" in payload.get(
        "contracts_and_boundaries", ""
    ):
        raise TransportError(
            "Architect output illegally included `FILE:`/`END_FILE` materialize blocks. Write contracts & anchors only."
        )

    lines = [
        f"RESULT: {payload['verdict']}",
        f"MODEL: {resolved.model} (alias={resolved.alias}, effort={resolved.effort}, tier={tier})",
        "",
        "## 1. System Invariants",
    ]
    lines.extend(f"- {inv}" for inv in payload.get("invariants", []))
    lines.extend(
        [
            "",
            "## 2. Data, State & Interface Contracts",
            payload["contracts_and_boundaries"].strip(),
            "",
            "## 3. Failure Modes, Idempotency & Recovery",
            payload["failure_and_recovery"].strip(),
            "",
            "## 4. Surgical Edit Anchors",
            "| File | Anchor | Change Intent | Done When |",
            "|---|---|---|---|",
        ]
    )
    for row in payload.get("edit_anchors", []):
        lines.append(
            f"| `{row['file']}` | `{row['anchor']}` | {row['intent']} | {row['done_when']} |"
        )

    probes = payload.get("missing_evidence_probes") or []
    if probes:
        lines.append("\n## 5. Required Evidence Probes")
        lines.extend(f"- {p}" for p in probes)

    return "\n".join(lines) + "\n"


def run_spec_gate(
    config: LoadedConfig,
    *,
    tier: int,
    prompt: str,
    timeout_seconds: int = 1200,
) -> SpecGateResult:
    """Invoke Tier 1 (Claude Opus) or Tier 2 (Claude Fable) Spec/Architecture gate."""
    role = "architect_tier1" if tier == 1 else "architect_tier2"
    resolved = config.resolve_role_model(role)
    cli_kind = "claude" if resolved.transport == "claude_headless" else "agy"
    exe = discover_cli_binary(cli_kind)
    cmd = build_headless_command(resolved, exe, spec_output_schema(), timeout_seconds=timeout_seconds)

    contract_footer = (
        "\n\n## Execution Contract\n"
        "Read-only run. Do NOT edit files. Do NOT pre-write source code or `FILE:`/`END_FILE` blocks.\n"
        "Define crisp invariants, data/API contracts, failure/recovery semantics, and surgical edit anchors.\n"
        "If runtime data properties are unknown, return `verdict: EVIDENCE_REQUIRED` with exact read-only probes."
    )
    before = capture_repo_snapshot(config.repo_root)
    proc = subprocess.run(
        cmd,
        cwd=config.repo_root,
        input=prompt + contract_footer,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )
    assert_repo_immutable(config.repo_root, before, f"Architect ({resolved.model})")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[-2000:]
        raise TransportError(f"Architect ({resolved.model}) exited {proc.returncode}:\n{detail}")

    payload = parse_headless_json(proc.stdout)
    verdict = payload.get("verdict")
    if verdict not in {"PASS", "EVIDENCE_REQUIRED"}:
        raise TransportError(f"Invalid architect verdict: {verdict!r}")

    markdown = compose_spec_markdown(payload, resolved, tier)
    return SpecGateResult(
        verdict=verdict,
        spec_markdown=markdown,
        model_used=resolved.model,
        effort_used=resolved.effort,
        executable=exe,
    )


def run_adversarial_risk_gate(
    config: LoadedConfig,
    *,
    prompt: str,
    scoped_files: list[str],
    timeout_seconds: int = 1200,
) -> RiskGateResult:
    """Invoke Tier 2 Cross-Model Adversarial Risk Gate (e.g. Claude Fable challenging Gemini code)."""
    resolved = config.resolve_role_model("adversarial_risk_gate")
    cli_kind = "claude" if resolved.transport == "claude_headless" else "agy"
    exe = discover_cli_binary(cli_kind)
    cmd = build_headless_command(
        resolved, exe, risk_gate_output_schema(), timeout_seconds=timeout_seconds
    )

    footer = (
        "\n\n## Adversarial Risk Gate Contract\n"
        "You are an independent cross-model risk gate challenging the implementation.\n"
        "Focus strictly on P0 (data loss/corruption, non-idempotent state divergence, security breach)\n"
        "and P1 (broken recovery/watermark/locking, contract drift, severe N+1/skew outage).\n"
        "Never return `PASS` if any P0 or P1 finding exists. Do not edit any file."
    )
    before = capture_repo_snapshot(config.repo_root)
    proc = subprocess.run(
        cmd,
        cwd=config.repo_root,
        input=prompt + footer,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )
    assert_repo_immutable(config.repo_root, before, f"Adversarial Risk Gate ({resolved.model})")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[-2000:]
        raise TransportError(f"Adversarial Risk Gate ({resolved.model}) exited {proc.returncode}:\n{detail}")

    payload = parse_headless_json(proc.stdout)
    verdict = str(payload.get("verdict", ""))
    findings = tuple(
        {
            "id": str(f["id"]),
            "severity": str(f["severity"]),
            "file": str(f.get("file", "")),
            "summary": str(f["summary"]),
        }
        for f in payload.get("findings", [])
    )
    if verdict == "PASS" and any(f["severity"] in {"P0", "P1"} for f in findings):
        raise TransportError(
            "Adversarial Risk Gate returned PASS despite open P0/P1 findings — rejected by invariant I-13."
        )

    return RiskGateResult(
        verdict=verdict,
        findings=findings,
        report_markdown=str(payload.get("report_markdown", "")).rstrip() + "\n",
        file_hashes=compute_file_hashes(config.repo_root, scoped_files),
        model_used=resolved.model,
        effort_used=resolved.effort,
        executable=exe,
    )
