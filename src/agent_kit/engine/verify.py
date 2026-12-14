"""Pluggable Deterministic Local Verifier (`ak verify`).

Enforces Invariant I-15 & I-20:
- Runs only lanes matching changed/scoped files (or `--all`).
- Scans for hardcoded literal secrets across text files.
- Diagnostic runs (`--diagnostic` or skipped required tools) NEVER record a passing gate.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_kit.config.loader import LoadedConfig
from agent_kit.engine.classifier import matches_any_glob

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hardcoded_credential",
        re.compile(
            r"""(?ix)
            (?:^|[\s"'`_])
            (?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret|postgres_password|db_password|password)
            ["']?\s*[:=]\s*["']
            (?!\$\{|<|ENC\[|change[-_]?me|dummy|example|test|none|\*{3,})
            ([A-Za-z0-9/+_.~-]{12,})
            ["']
            """
        ),
    ),
    (
        "private_key_pem",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?PRIVATE KEY-----"),
    ),
)


@dataclass(frozen=True)
class LaneOutcome:
    name: str
    status: str  # "PASS", "FAIL", "SKIP", "DIAGNOSTIC"
    files_checked: int
    detail: str


@dataclass(frozen=True)
class VerifyReport:
    passed: bool
    gate_eligible: bool
    outcomes: tuple[LaneOutcome, ...]


def discover_candidate_files(
    repo_root: Path,
    exclude_globs: list[str],
    explicit_files: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Discover changed or tracked files relative to `repo_root`; returns `(existing_files, missing_explicit)`."""
    if explicit_files is not None:
        existing: list[str] = []
        missing: list[str] = []
        for f in explicit_files:
            norm = f.replace("\\", "/")
            if matches_any_glob(norm, exclude_globs):
                continue
            if (repo_root / norm).is_file():
                existing.append(norm)
            else:
                missing.append(norm)
        return sorted(set(existing)), sorted(set(missing))

    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        proc = None

    if proc is not None and proc.returncode == 0 and proc.stdout:
        found: list[str] = []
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
                # In -z format, rename/copy carries the destination first, followed by origin path
                idx += 1
            if not matches_any_glob(rel, exclude_globs) and (repo_root / rel).is_file():
                found.append(rel)
        if found:
            return sorted(set(found)), []

    all_files: list[str] = []
    for p in repo_root.rglob("*"):
        if p.is_file():
            rel = p.relative_to(repo_root).as_posix()
            if not matches_any_glob(rel, exclude_globs):
                all_files.append(rel)
    return sorted(all_files), []


def _run_builtin_json(repo_root: Path, files: list[str]) -> tuple[bool, str]:
    for rel in files:
        try:
            json.loads((repo_root / rel).read_text(encoding="utf-8-sig"))
        except Exception as exc:
            return False, f"{rel}: {exc}"
    return True, "valid JSON"


def _run_builtin_toml(repo_root: Path, files: list[str]) -> tuple[bool, str]:
    for rel in files:
        try:
            tomllib.loads((repo_root / rel).read_text(encoding="utf-8"))
        except Exception as exc:
            return False, f"{rel}: {exc}"
    return True, "valid TOML"


def _run_builtin_notebook(repo_root: Path, files: list[str]) -> tuple[bool, str]:
    for rel in files:
        try:
            doc = json.loads((repo_root / rel).read_text(encoding="utf-8-sig"))
            cells = doc.get("cells")
            if not isinstance(cells, list):
                return False, f"{rel}: missing `cells` array"
            for idx, cell in enumerate(cells):
                if not isinstance(cell, dict) or "cell_type" not in cell or "source" not in cell:
                    return False, f"{rel}: malformed cell #{idx}"
        except Exception as exc:
            return False, f"{rel}: {exc}"
    return True, "valid Jupyter/Fabric notebook structure"


def _run_builtin_python_ast(repo_root: Path, files: list[str]) -> tuple[bool, str]:
    for rel in files:
        try:
            src = (repo_root / rel).read_text(encoding="utf-8-sig")
            ast.parse(src, filename=rel)
        except SyntaxError as exc:
            return False, f"{rel}:{exc.lineno}: {exc.msg}"
    return True, "valid Python AST syntax"


def _run_builtin_secrets(repo_root: Path, files: list[str]) -> tuple[bool, str]:
    binary_exts = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".xlsx", ".zip", ".whl", ".db"}
    for rel in files:
        path = repo_root / rel
        if path.suffix.lower() in binary_exts or path.stat().st_size > 2_000_000:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in SECRET_PATTERNS:
            match = pattern.search(text)
            if match:
                return False, f"{rel}: potential secret detected ({label})"
    return True, "zero literal secrets detected"


def run_verify(
    config: LoadedConfig,
    *,
    files: list[str] | None = None,
    diagnostic: bool = False,
    require_files_exist: bool = False,
) -> VerifyReport:
    """Run deterministic verification lanes configured for the project."""
    verify_cfg = config.data.get("verify", {})
    exclude_globs: list[str] = list(verify_cfg.get("exclude_globs", []))
    candidates, missing_explicit = discover_candidate_files(config.repo_root, exclude_globs, files)
    lanes: dict[str, Any] = verify_cfg.get("lanes", {})

    outcomes: list[LaneOutcome] = []
    any_failed = False
    any_diagnostic = diagnostic

    if require_files_exist and missing_explicit:
        any_failed = True
        outcomes.append(
            LaneOutcome(
                "scope_existence",
                "FAIL",
                len(missing_explicit),
                f"missing scoped file(s): {', '.join(missing_explicit)}",
            )
        )

    for lane_name, spec in lanes.items():
        if not spec.get("enabled", True):
            continue
        globs: list[str] = list(spec.get("globs", ["**/*"]))
        matched = [f for f in candidates if matches_any_glob(f, globs)]
        if not matched:
            outcomes.append(LaneOutcome(lane_name, "SKIP", 0, "no matching files"))
            continue

        for req in spec.get("required_files", []):
            if not (config.repo_root / req).exists():
                outcomes.append(LaneOutcome(lane_name, "SKIP", 0, f"missing {req}"))
                matched = []
                break
        if not matched:
            continue

        kind = spec.get("kind", "command")
        is_lane_diag = bool(spec.get("diagnostic_only", False)) or diagnostic

        if kind == "builtin_json":
            ok, msg = _run_builtin_json(config.repo_root, matched)
        elif kind == "builtin_toml":
            ok, msg = _run_builtin_toml(config.repo_root, matched)
        elif kind == "builtin_notebook":
            ok, msg = _run_builtin_notebook(config.repo_root, matched)
        elif kind == "builtin_python_ast":
            ok, msg = _run_builtin_python_ast(config.repo_root, matched)
        elif kind == "builtin_secrets":
            ok, msg = _run_builtin_secrets(config.repo_root, matched)
        elif kind == "command":
            raw_cmd: list[str] = list(spec.get("command", []))
            cwd = config.repo_root / spec["cwd"] if spec.get("cwd") else config.repo_root
            mvnw_name = "mvnw.cmd" if os.name == "nt" else "mvnw"
            built_cmd: list[str] = []
            for token in raw_cmd:
                if token == "{python}":
                    built_cmd.append(sys.executable)
                elif token == "{mvnw}":
                    local_mvnw = cwd / mvnw_name
                    built_cmd.append(str(local_mvnw) if local_mvnw.is_file() else "mvn")
                elif token == "{files}":
                    built_cmd.extend(matched)
                else:
                    built_cmd.append(token)
            if not built_cmd:
                ok = False
                msg = "empty command configured for lane"
            else:
                exe_tok = built_cmd[0]
                if not Path(exe_tok).is_file():
                    resolved_exe = shutil.which(exe_tok)
                    if resolved_exe:
                        built_cmd[0] = resolved_exe
                try:
                    proc = subprocess.run(
                        built_cmd,
                        cwd=cwd,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=900,
                        check=False,
                    )
                    ok = proc.returncode == 0
                    out = (proc.stdout + "\n" + proc.stderr).strip()
                    msg = out.splitlines()[-1][:240] if out else f"exit={proc.returncode}"
                    if not ok and out:
                        msg = "\n".join(out.splitlines()[-8:])
                except FileNotFoundError as exc:
                    if diagnostic:
                        outcomes.append(LaneOutcome(lane_name, "DIAGNOSTIC", len(matched), f"missing tool: {exc}"))
                        any_diagnostic = True
                        continue
                    ok = False
                    msg = f"required verification tool missing: {exc}"
        else:
            ok = False
            msg = f"unknown lane kind {kind!r}"

        if not ok:
            any_failed = True
            outcomes.append(LaneOutcome(lane_name, "FAIL", len(matched), msg))
        elif is_lane_diag:
            any_diagnostic = True
            outcomes.append(LaneOutcome(lane_name, "DIAGNOSTIC", len(matched), msg))
        else:
            outcomes.append(LaneOutcome(lane_name, "PASS", len(matched), msg))

    passed = not any_failed
    gate_eligible = passed and not any_diagnostic and len(candidates) > 0
    return VerifyReport(
        passed=passed,
        gate_eligible=gate_eligible,
        outcomes=tuple(outcomes),
    )
