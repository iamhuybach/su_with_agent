"""Structured YAML Task Store and Bilingual Operator Renderer.

Replaces fragile Markdown heading regex-scraping with a single structured `task.yaml`
per Tier 1 / Tier 2 task, auto-rendering concise English context packs for LLMs
and clean Vietnamese closeouts / decision summaries for the human operator.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

import yaml

from agent_kit.config.defaults import LOCALE_STRINGS
from agent_kit.config.loader import LoadedConfig
from agent_kit.engine.classifier import TierClassification, classify_change

TASK_ID_RE = re.compile(r"^\d{8}-[a-z0-9]+(?:-[a-z0-9]+)*$")

VALID_STATUSES = {
    "triage",
    "waiting_evidence",
    "waiting_spec",
    "implementing",
    "verifying",
    "reviewing",
    "waiting_runtime",
    "user_decision",
    "ready_to_commit",
    "done",
}

VALID_GATE_STATES = {
    "not_required",
    "pending",
    "pass",
    "fix_required",
    "evidence_required",
    "user_decision",
}

VALID_DISPOSITIONS = {"open", "fixed", "accepted-risk", "rejected-false-positive", "backlog"}
VALID_SEVERITIES = {"P0", "P1", "P2", "P3"}
REQUIRED_GATES = {
    "evidence",
    "spec",
    "local_verify",
    "specialist_review",
    "adversarial_risk_gate",
    "runtime",
}


class TaskError(ValueError):
    """Raised on invalid task state transitions or invariant violations."""


def tasks_root(repo_root: Path) -> Path:
    return repo_root.resolve() / ".ai" / "tasks"


def task_dir(repo_root: Path, task_id: str) -> Path:
    if not TASK_ID_RE.fullmatch(task_id):
        raise TaskError(f"Invalid task ID {task_id!r}. Expected YYYYMMDD-kebab-slug.")
    return tasks_root(repo_root) / task_id


def create_task(
    config: LoadedConfig,
    *,
    slug: str,
    title: str,
    files: list[str],
    signals: list[str] | None = None,
    behavior_change: bool = True,
    design_needed: bool | None = None,
    explicit_risk: str | None = None,
    date_prefix: str | None = None,
) -> tuple[Path, dict[str, Any], TierClassification]:
    """Create a structured Tier 1 or Tier 2 task directory (or advise Tier 0 fast-path)."""
    clean_slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
    if not clean_slug:
        raise TaskError("Task slug must contain alphanumeric characters.")

    classification = classify_change(
        config,
        files=files,
        signals=signals,
        behavior_change=behavior_change,
        design_needed=design_needed,
        explicit_risk=explicit_risk,
    )

    today = date_prefix or dt.date.today().strftime("%Y%m%d")
    tid = f"{today}-{clean_slug}"
    tdir = task_dir(config.repo_root, tid)
    if tdir.exists():
        raise TaskError(f"Task already exists: {tdir}")

    tdir.mkdir(parents=True, exist_ok=False)
    (tdir / "evidence" / "probes").mkdir(parents=True, exist_ok=True)
    (tdir / "evidence" / "results").mkdir(parents=True, exist_ok=True)
    (tdir / "reviews").mkdir(parents=True, exist_ok=True)

    initial_status = (
        "waiting_evidence"
        if classification.evidence_required
        else ("waiting_spec" if classification.spec_required else "implementing")
    )

    main_model = config.resolve_role_model("main")
    models_block: dict[str, Any] = {
        "main": {
            "alias": main_model.alias,
            "transport": main_model.transport,
            "expected": main_model.model,
            "effort": main_model.effort,
            "actual": "",
        }
    }
    if classification.architect_model is not None and classification.architect_role is not None:
        am = classification.architect_model
        models_block["architect"] = {
            "role": classification.architect_role,
            "alias": am.alias,
            "transport": am.transport,
            "expected": am.model,
            "effort": am.effort,
            "actual": "",
        }
    if classification.adversarial_model is not None:
        rm = classification.adversarial_model
        models_block["adversarial_risk_gate"] = {
            "alias": rm.alias,
            "transport": rm.transport,
            "expected": rm.model,
            "effort": rm.effort,
            "actual": "",
        }

    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    runtime_req = "runtime_proof_required" in (signals or []) or classification.tier == 2

    state: dict[str, Any] = {
        "schema_version": 1,
        "task": {
            "id": tid,
            "title": title,
            "tier": classification.tier,
            "tier_label": classification.tier_label,
            "status": initial_status,
            "created_at": now_iso,
            "updated_at": now_iso,
        },
        "classification": {
            "risk_level": classification.risk_level,
            "behavior_change": behavior_change,
            "signals": list(signals or []),
            "rationale": list(classification.rationale),
        },
        "scope": {
            "files": list(files),
        },
        "models": models_block,
        "review_plan": {
            "round": 0,
            "max_rounds": 2,
            "specialists": [
                {
                    "id": r.id,
                    "agent_name": r.agent_name,
                    "alias": r.alias,
                    "model": r.model,
                    "effort": r.effort,
                    "reasons": list(r.reasons),
                }
                for r in classification.routed_reviewers
            ],
        },
        "gates": {
            "evidence": "pending" if classification.evidence_required else "not_required",
            "spec": "pending" if classification.spec_required else "not_required",
            "local_verify": "pending",
            "specialist_review": "pending" if classification.tier >= 1 else "not_required",
            "adversarial_risk_gate": (
                "pending" if classification.adversarial_gate_required else "not_required"
            ),
            "runtime": "pending" if runtime_req else "not_required",
        },
        "decisions": [],
        "findings": [],
        "summary": {
            "done": [],
            "next_action": f"Complete phase `{initial_status}`",
            "waiting_on": "evidence_probe" if initial_status == "waiting_evidence" else "agent",
        },
    }

    validate_task_state(state)
    save_task(tdir, state)
    return tdir, state, classification


def load_task(repo_root: Path, task_id: str) -> tuple[Path, dict[str, Any]]:
    tdir = task_dir(repo_root, task_id)
    state_file = tdir / "task.yaml"
    if not state_file.is_file():
        raise TaskError(f"Task file missing: {state_file}")
    data = yaml.safe_load(state_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TaskError(f"Corrupt task.yaml in {tdir}")
    validate_task_state(data)
    return tdir, data


def save_task(tdir: Path, state: dict[str, Any]) -> None:
    validate_task_state(state)
    state["task"]["updated_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tdir / "task.yaml").write_text(
        yaml.safe_dump(state, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def open_blocking_findings(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Return unresolved P0/P1 findings."""
    blocking: list[dict[str, Any]] = []
    for item in state.get("findings", []):
        if (
            item.get("severity") in {"P0", "P1"}
            and item.get("disposition", "open") == "open"
        ):
            blocking.append(item)
    return blocking


def validate_task_state(state: dict[str, Any]) -> None:
    """Enforce core task state invariants (I-13: no PASS/ready_to_commit with open P0/P1 or pending gates)."""
    if state.get("schema_version") != 1:
        raise TaskError(f"Unsupported task schema_version: {state.get('schema_version')!r}")
    task_meta = state.get("task", {})
    status = task_meta.get("status")
    if status not in VALID_STATUSES:
        raise TaskError(f"Invalid task status {status!r}. Allowed: {sorted(VALID_STATUSES)}")

    gates = state.get("gates", {})
    if not isinstance(gates, dict) or not REQUIRED_GATES.issubset(gates.keys()):
        missing_g = sorted(REQUIRED_GATES - set(gates.keys() if isinstance(gates, dict) else []))
        raise TaskError(f"Task `gates` missing canonical keys: {missing_g}")
    for gname, gval in gates.items():
        if gval not in VALID_GATE_STATES:
            raise TaskError(f"Gate {gname!r} has invalid state {gval!r}.")

    if gates.get("spec") == "pass" and gates.get("evidence") not in {"pass", "not_required"}:
        raise TaskError("Upstream gate violation: `evidence` must pass before `spec` can pass.")
    if gates.get("specialist_review") == "pass" and (
        gates.get("evidence") not in {"pass", "not_required"}
        or gates.get("spec") not in {"pass", "not_required"}
    ):
        raise TaskError("Upstream gate violation: `evidence` and `spec` must pass before `specialist_review`.")

    for finding in state.get("findings", []):
        sev = finding.get("severity")
        disp = finding.get("disposition", "open")
        if sev not in VALID_SEVERITIES:
            raise TaskError(f"Finding {finding.get('id')!r} has invalid severity {sev!r}.")
        if disp not in VALID_DISPOSITIONS:
            raise TaskError(f"Finding {finding.get('id')!r} has invalid disposition {disp!r}.")

    blocking = open_blocking_findings(state)
    if gates.get("specialist_review") == "pass" and gates.get("local_verify") != "pass":
        raise TaskError(
            "Test-before-review invariant violated: `gates.local_verify` must be 'pass' before `specialist_review` can pass."
        )
    if status == "reviewing" and gates.get("local_verify") != "pass":
        raise TaskError(
            "Test-before-review invariant violated: `gates.local_verify` must be 'pass' before entering `reviewing`."
        )
    if gates.get("adversarial_risk_gate") == "pass" and (
        gates.get("local_verify") != "pass"
        or gates.get("specialist_review") not in {"pass", "not_required"}
    ):
        raise TaskError(
            "Gate order invariant violated: `local_verify` and `specialist_review` must pass before `adversarial_risk_gate`."
        )
    if blocking and gates.get("specialist_review") == "pass":
        ids = [f["id"] for f in blocking]
        raise TaskError(
            f"Invariant violation: `gates.specialist_review` cannot be 'pass' while P0/P1 findings remain open: {ids}"
        )
    if blocking and gates.get("adversarial_risk_gate") == "pass":
        ids = [f["id"] for f in blocking]
        raise TaskError(
            f"Invariant violation: `gates.adversarial_risk_gate` cannot be 'pass' while P0/P1 findings remain open: {ids}"
        )

    if status in {"ready_to_commit", "done"}:
        if blocking:
            raise TaskError(
                f"Cannot enter {status!r} with open P0/P1 findings: {[f['id'] for f in blocking]}"
            )
        unmet = [
            g for g, val in gates.items() if val not in {"pass", "not_required"}
        ]
        if unmet:
            raise TaskError(f"Cannot enter {status!r} while required gates are unmet: {unmet}")


def add_decision(
    state: dict[str, Any],
    *,
    decision_id: str,
    topic: str,
    summary_vi: str,
    approved_by: str = "agent",
) -> None:
    """Upsert a structured decision record (replaces manual Vietnamese table editing)."""
    decisions: list[dict[str, Any]] = state.setdefault("decisions", [])
    today = dt.date.today().isoformat()
    entry = {
        "id": decision_id,
        "topic": topic,
        "decision": summary_vi,
        "approved_by": approved_by,
        "date": today,
    }
    for idx, existing in enumerate(decisions):
        if existing.get("id") == decision_id:
            decisions[idx] = entry
            return
    decisions.append(entry)


def invalidate_verification_gates(
    state: dict[str, Any],
    *,
    verify_state: str = "pending",
) -> None:
    """Reset `local_verify` and any downstream `pass` review/risk/runtime gates after edits or failures."""
    gates = state.get("gates", {})
    gates["local_verify"] = verify_state
    for downstream in ("specialist_review", "adversarial_risk_gate", "runtime"):
        if gates.get(downstream) == "pass":
            gates[downstream] = "pending"
    if state.get("task", {}).get("status") in {"reviewing", "ready_to_commit", "done"}:
        state["task"]["status"] = "implementing"


def record_findings(
    state: dict[str, Any],
    findings: list[dict[str, str]],
    *,
    source: str,
) -> None:
    """Merge structured review findings into `task.yaml` (new findings always start `open`)."""
    existing_by_id = {item["id"]: item for item in state.setdefault("findings", [])}
    for f in findings:
        fid = str(f["id"])
        entry = {
            "id": fid,
            "severity": str(f["severity"]),
            "source": source,
            "file": str(f.get("file", "")),
            "summary": str(f.get("summary", "")),
            "disposition": "open",
            "note": "",
        }
        if fid in existing_by_id:
            if existing_by_id[fid].get("disposition") in {"accepted-risk", "rejected-false-positive"}:
                continue
        existing_by_id[fid] = entry
    state["findings"] = list(existing_by_id.values())


def resolve_finding(
    state: dict[str, Any],
    *,
    finding_id: str,
    disposition: str,
    note: str,
    by_user: bool = False,
) -> None:
    if disposition not in VALID_DISPOSITIONS:
        raise TaskError(f"Invalid disposition {disposition!r}.")
    if disposition == "accepted-risk" and not by_user:
        raise TaskError("Only the user (`--by-user`) may set `accepted-risk`.")
    for item in state.get("findings", []):
        if item.get("id") == finding_id:
            item["disposition"] = disposition
            item["note"] = note
            return
    raise TaskError(f"Finding {finding_id!r} not found.")


def render_context_pack(
    tdir: Path,
    state: dict[str, Any],
    max_lines: int = 120,
    *,
    store: Any | None = None,
) -> str:
    """Render an ultra-compact English context digest for LLM consumption (<800 tokens)."""
    task = state["task"]
    gates = state["gates"]
    blocking = open_blocking_findings(state)
    scope_files = list(state["scope"]["files"])
    lines = [
        f"# Task Context: {task['id']} ({task['tier_label']})",
        f"- Title: {task['title']}",
        f"- Status: `{task['status']}` | Risk: `{state['classification']['risk_level']}`",
        "- Gates: " + ", ".join(f"{k}={v}" for k, v in gates.items() if v != "not_required"),
        f"- Scope files ({len(scope_files)}): " + ", ".join(scope_files[:12]),
    ]
    spec_path = tdir / "spec.md"
    if spec_path.is_file():
        lines.append(f"- Spec: `{spec_path.as_posix()}` (use `ak toc` / `ak show` if >20KB)")
    if state.get("decisions"):
        lines.append("## Active Decisions")
        for dec in state["decisions"][-8:]:
            lines.append(f"- [{dec['id']}] {dec['topic']}: {dec['decision']} ({dec['approved_by']})")
    if blocking:
        lines.append("## Open Blocking Findings (P0/P1)")
        for item in blocking:
            lines.append(
                f"- [{item['id']}] ({item['severity']}, {item.get('file', 'repo')}): {item['summary']}"
            )
    if store is not None:
        scoped_hits = store.match_scoped_memories(scope_files, max_chars_per_scope=700)
        if scoped_hits:
            lines.append("## Scoped Domain Gotchas (Auto-Recalled)")
            for domain, body in scoped_hits[:2]:
                lines.append(f"### {domain}")
                lines.extend(body.splitlines()[:6])
        query_tokens = [Path(f).stem for f in scope_files[:4]] + str(task.get("title", "")).split()[:4]
        query = " ".join(tok for tok in query_tokens if len(tok) >= 3)
        if query:
            try:
                ep_hits = store.search_episodes(query, project_only=True, limit=3)
            except Exception:
                ep_hits = []
            if ep_hits:
                lines.append("## Historical Sharp Edges (FTS5 Auto-Recalled)")
                for hit in ep_hits:
                    lines.append(f"- [{hit.category}] {hit.title}: {hit.content[:180]}")
    summary = state.get("summary", {})
    if summary.get("next_action"):
        lines.append(f"## Next Action\n- {summary['next_action']}")
    return "\n".join(lines[:max_lines])


def render_closeout(
    config: LoadedConfig,
    state: dict[str, Any],
    *,
    pending_proposals_count: int = 0,
) -> str:
    """Render standardized bilingual/Vietnamese closeout directly from structured `task.yaml`."""
    lang = config.data.get("language", {}).get("operator", "vi")
    labels = LOCALE_STRINGS.get(lang, LOCALE_STRINGS["vi"])
    task = state["task"]
    summary = state.get("summary", {})
    gates = state.get("gates", {})
    blocking = open_blocking_findings(state)

    done_items: list[str] = list(summary.get("done") or [])
    if not done_items:
        done_items = [f"Task `{task['id']}` đang ở trạng thái `{task['status']}` ({task['tier_label']})."]

    parts = [f"## {labels['closeout_done']}"]
    parts.extend(f"- {item}" for item in done_items)

    if state.get("decisions"):
        parts.append(f"\n## {labels['closeout_decisions']}")
        for dec in state["decisions"][-5:]:
            parts.append(f"- **{dec['id']} ({dec['topic']})**: {dec['decision']}")

    parts.append(f"\n## {labels['closeout_user_actions']}")
    actions: list[str] = []
    if gates.get("evidence") in {"pending", "evidence_required"}:
        actions.append(f"Chạy hoặc duyệt Evidence Probe: `ak probe run --task {task['id']}`.")
    if gates.get("runtime") == "pending" and task["status"] == "waiting_runtime":
        actions.append("Kiểm tra bước Runtime Runbook và xác nhận kết quả.")
    if blocking:
        actions.append(
            f"Còn {len(blocking)} finding mức P0/P1 chưa đóng: {', '.join(f['id'] for f in blocking)}."
        )
    if task["status"] == "ready_to_commit":
        actions.append(labels["ready_for_commit"])
    if not actions:
        actions.append(labels["nothing_pending"])
    parts.extend(f"- {act}" for act in actions)

    parts.append(f"\n## {labels['closeout_waiting']}")
    parts.append(f"- Trạng thái: `{task['status']}` | Đang chờ: `{summary.get('waiting_on', 'user')}`")

    if pending_proposals_count > 0:
        parts.append(f"\n## {labels['closeout_learning']}")
        parts.append(
            f"- Có **{pending_proposals_count}** bài học / `SKILL.md` mới trong hàng đợi. Chạy `ak learn list` hoặc `ak learn approve --all` để áp dụng."
        )

    return "\n".join(parts) + "\n"
