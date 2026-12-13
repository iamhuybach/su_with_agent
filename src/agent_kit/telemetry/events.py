"""Unified Event Bus & Mission Control State Aggregator.

Powers BOTH visualization surfaces from one zero-bloat local data source:
1. Native Antigravity Side-Pane / Global MCP App (`ui://ak-mission-control/dashboard.html`)
2. Local Multi-Project Real-Time Web Dashboard (`ak ui` over HTTP + SSE)
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from agent_kit.config.loader import load_config
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.store import MemoryStore, global_memory_home


def register_project(repo_root: Path, project_id: str, project_name: str) -> None:
    """Register project root in `~/.agent-kit/projects.json` for multi-project dashboard switching."""
    repo_root = repo_root.resolve()
    try:
        ghome = global_memory_home()
        ghome.mkdir(parents=True, exist_ok=True)
        reg_path = ghome / "projects.json"
        existing: dict[str, Any] = {}
        if reg_path.is_file():
            existing = json.loads(reg_path.read_text(encoding="utf-8"))
        existing[project_id] = {
            "id": project_id,
            "name": project_name,
            "path": str(repo_root),
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        reg_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception:
        # Sandboxed runs degrade gracefully without failing workflow commands
        pass


def list_registered_projects(current_repo: Path) -> list[dict[str, str]]:
    current_repo = current_repo.resolve()
    projects: dict[str, dict[str, str]] = {}
    try:
        reg_path = global_memory_home() / "projects.json"
        if reg_path.is_file():
            raw = json.loads(reg_path.read_text(encoding="utf-8"))
            for pid, info in raw.items():
                if Path(info.get("path", "")).is_dir():
                    projects[pid] = {
                        "id": str(pid),
                        "name": str(info.get("name", pid)),
                        "path": str(info["path"]),
                    }
    except Exception:
        pass

    try:
        cfg = load_config(current_repo)
        pid = cfg.data["project"]["id"]
        projects[pid] = {
            "id": pid,
            "name": cfg.data["project"]["name"],
            "path": str(current_repo),
        }
    except Exception:
        projects[current_repo.name] = {
            "id": current_repo.name,
            "name": current_repo.name,
            "path": str(current_repo),
        }
    return sorted(projects.values(), key=lambda x: x["id"])


def emit_event(
    repo_root: Path,
    *,
    event_type: str,
    task_id: str = "",
    actor: str = "ak",
    model: str = "",
    effort: str = "",
    status: str = "info",
    duration_ms: int = 0,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a structured workflow telemetry event into `<repo>/.ai/events.jsonl`."""
    repo_root = repo_root.resolve()
    ai_dir = repo_root / ".ai"
    ai_dir.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    ev_id = "ev-" + hashlib.sha256(f"{now}:{event_type}:{task_id}:{actor}".encode("utf-8")).hexdigest()[:10]
    record: dict[str, Any] = {
        "event_id": ev_id,
        "timestamp": now,
        "event_type": event_type,
        "task_id": task_id,
        "actor": actor,
        "model": model,
        "effort": effort,
        "status": status,
        "duration_ms": int(duration_ms),
        "details": details or {},
    }
    try:
        with (ai_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return record


def read_recent_events(repo_root: Path, limit: int = 40) -> list[dict[str, Any]]:
    ev_file = repo_root.resolve() / ".ai" / "events.jsonl"
    if not ev_file.is_file():
        return []
    lines = ev_file.read_text(encoding="utf-8", errors="replace").splitlines()
    events: list[dict[str, Any]] = []
    for ln in reversed(lines[-limit:]):
        if ln.strip():
            try:
                events.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
    return events


def build_task_dag(
    cfg_data: dict[str, Any],
    task_state: dict[str, Any],
    events: list[dict[str, Any]],
    tdir: Path,
) -> dict[str, Any]:
    """Construct the live 3-Tier Workflow DAG (nodes + edges + model/effort/latency metadata)."""
    task = task_state["task"]
    tid = task["id"]
    tier = int(task.get("tier", 1))
    cur_status = task.get("status", "triage")
    gates = task_state.get("gates", {})
    models = task_state.get("models", {})
    aliases = cfg_data.get("model_aliases", {})

    # Compute latest duration_ms per event_type for this task
    durations: dict[str, int] = {}
    for ev in reversed(events):
        if ev.get("task_id") == tid and ev.get("duration_ms"):
            durations[str(ev.get("event_type"))] = int(ev["duration_ms"])

    main_m = models.get("main", aliases.get("main_orchestrator", {}))
    arch_m = models.get(
        "architect",
        aliases.get("architect_standard" if tier == 1 else "architect_complex", {}),
    )
    adv_m = models.get("adversarial_risk_gate", aliases.get("adversarial_gate", {}))

    specialists = task_state.get("review_plan", {}).get("specialists", [])

    # Check SHA-256 hashes from adversarial-risk.json if present
    file_hashes: dict[str, str] = {}
    adv_json = tdir / "reviews" / "adversarial-risk.json"
    if adv_json.is_file():
        try:
            file_hashes = json.loads(adv_json.read_text(encoding="utf-8")).get("file_hashes", {})
        except Exception:
            pass

    impl_state = (
        "running"
        if cur_status == "implementing"
        else (
            "pass"
            if cur_status in {"verifying", "reviewing", "waiting_runtime", "ready_to_commit", "done"}
            or gates.get("local_verify") == "pass"
            else "pending"
        )
    )

    nodes: list[dict[str, Any]] = [
        {
            "id": "classify",
            "label": f"1. Classify ({task.get('tier_label', f'Tier {tier}')})",
            "stage": "plan",
            "status": "pass",
            "model": "ak-classifier",
            "effort": "deterministic",
            "duration_ms": durations.get("task_created", 5),
            "subtitle": f"Risk: {task_state.get('classification', {}).get('risk_level', 'medium')}",
        },
        {
            "id": "evidence",
            "label": "2. Hybrid Evidence Probe",
            "stage": "plan",
            "status": "running" if cur_status == "waiting_evidence" else gates.get("evidence", "not_required"),
            "model": "read-only SQL / Fabric",
            "effort": "LIMIT 50 + PII redact",
            "duration_ms": durations.get("probe_run", 0),
            "subtitle": "Postgres Auto / Fabric SQL",
        },
        {
            "id": "spec",
            "label": "3. Architecture & Contract Spec",
            "stage": "plan",
            "status": "running" if cur_status == "waiting_spec" else gates.get("spec", "not_required"),
            "model": str(arch_m.get("actual") or arch_m.get("expected") or arch_m.get("model") or "n/a"),
            "effort": str(arch_m.get("effort") or "n/a"),
            "duration_ms": durations.get("spec_gate", 0),
            "subtitle": "Claude Opus (T1) / Fable (T2)",
        },
        {
            "id": "implement",
            "label": "4. Main Implementation",
            "stage": "build",
            "status": impl_state,
            "model": str(main_m.get("actual") or main_m.get("expected") or main_m.get("model") or "gemini-pro"),
            "effort": str(main_m.get("effort") or "high"),
            "duration_ms": 0,
            "subtitle": f"{len(task_state.get('scope', {}).get('files', []))} scoped file(s)",
        },
        {
            "id": "verify",
            "label": "5. Gate 1: Deterministic Test",
            "stage": "test",
            "status": "running" if cur_status == "verifying" else gates.get("local_verify", "pending"),
            "model": "ak verify (0 tokens)",
            "effort": "strict (no-diagnostic)",
            "duration_ms": durations.get("verify_run", 0),
            "subtitle": "AST / Pytest / Notebook / SQL / Secrets",
        },
        {
            "id": "specialist_review",
            "label": f"6. Gate 2: Parallel Review ({len(specialists)})",
            "stage": "review",
            "status": "running" if cur_status == "reviewing" else gates.get("specialist_review", "not_required"),
            "model": "Antigravity Subagents",
            "effort": f"Round {task_state.get('review_plan', {}).get('round', 0)}/{task_state.get('review_plan', {}).get('max_rounds', 2)}",
            "duration_ms": durations.get("specialist_review", 0),
            "subtitle": ", ".join(s["id"].replace("-reviewer", "") for s in specialists[:3]) or "none",
            "specialists": specialists,
        },
        {
            "id": "adversarial_gate",
            "label": "7. Gate 3: Adversarial Risk Gate",
            "stage": "review",
            "status": gates.get("adversarial_risk_gate", "not_required"),
            "model": str(adv_m.get("actual") or adv_m.get("expected") or adv_m.get("model") or "n/a"),
            "effort": str(adv_m.get("effort") or "medium"),
            "duration_ms": durations.get("adversarial_risk_gate", 0),
            "subtitle": f"Cross-Model SHA-256 ({len(file_hashes)} files)" if file_hashes else "Cross-Model Challenge",
        },
        {
            "id": "closeout",
            "label": "8. Gate 4: Runtime & Closeout",
            "stage": "close",
            "status": (
                "pass"
                if cur_status in {"ready_to_commit", "done"}
                else ("running" if cur_status == "waiting_runtime" else gates.get("runtime", "pending"))
            ),
            "model": "Vietnamese Closeout + Curator",
            "effort": cur_status,
            "duration_ms": 0,
            "subtitle": "Ready to commit on user request",
        },
    ]

    edges = [
        {"from": "classify", "to": "evidence"},
        {"from": "evidence", "to": "spec"},
        {"from": "spec", "to": "implement"},
        {"from": "implement", "to": "verify"},
        {"from": "verify", "to": "specialist_review"},
        {"from": "specialist_review", "to": "adversarial_gate"},
        {"from": "adversarial_gate", "to": "closeout"},
    ]

    return {
        "nodes": nodes,
        "edges": edges,
        "file_hashes": file_hashes,
    }


def collect_dashboard_state(
    repo_root: Path,
    *,
    selected_task_id: str | None = None,
    global_home: Path | None = None,
) -> dict[str, Any]:
    """Collect full Mission Control snapshot for a repository."""
    repo_root = repo_root.resolve()
    cfg = load_config(repo_root)
    proj = cfg.data["project"]
    mem_cfg = cfg.data.get("memory", {})

    store = MemoryStore(
        repo_root,
        project_id=proj["id"],
        global_home=global_home,
        user_max_chars=int(mem_cfg.get("user_max_chars", 1500)),
        project_max_chars=int(mem_cfg.get("project_max_chars", 2500)),
    )
    curator = LearningCurator(store)
    events = read_recent_events(repo_root, limit=50)

    # Load tasks newest-first
    tasks_dir = repo_root / ".ai" / "tasks"
    tasks_summary: list[dict[str, Any]] = []
    selected_state: dict[str, Any] | None = None
    selected_tdir: Path | None = None

    if tasks_dir.is_dir():
        for tfile in sorted(tasks_dir.glob("*/task.yaml"), reverse=True):
            try:
                tdata = yaml.safe_load(tfile.read_text(encoding="utf-8"))
                if not isinstance(tdata, dict) or not isinstance(tdata.get("task"), dict):
                    continue
                tmeta = tdata["task"]
                tid = str(tmeta.get("id", tfile.parent.name))
                tasks_summary.append(
                    {
                        "id": tid,
                        "title": str(tmeta.get("title", "")),
                        "tier": int(tmeta.get("tier", 1)),
                        "tier_label": str(tmeta.get("tier_label", "")),
                        "status": str(tmeta.get("status", "")),
                        "updated_at": str(tmeta.get("updated_at", "")),
                    }
                )
                if selected_state is None and (selected_task_id is None or tid == selected_task_id):
                    selected_state = tdata
                    selected_tdir = tfile.parent
            except Exception:
                continue

    dag_bundle: dict[str, Any] = {"nodes": [], "edges": [], "file_hashes": {}}
    verify_lanes: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    scope_files: list[str] = []

    if selected_state is not None and selected_tdir is not None:
        dag_bundle = build_task_dag(cfg.data, selected_state, events, selected_tdir)
        verify_lanes = list(selected_state.get("last_verify", {}).get("lanes", []))
        findings = list(selected_state.get("findings", []))
        decisions = list(selected_state.get("decisions", []))
        scope_files = list(selected_state.get("scope", {}).get("files", []))
    else:
        # Tier 0 repo-level verify fallback
        last_v = repo_root / ".ai" / "last_verify.json"
        if last_v.is_file():
            try:
                verify_lanes = json.loads(last_v.read_text(encoding="utf-8")).get("lanes", [])
            except Exception:
                pass

    # Enrich pending proposals with staged SKILL.md preview if present
    pending: list[dict[str, Any]] = []
    staged_root = (repo_root / ".ai" / "memory" / "staged_skills").resolve()
    for prop in curator.pending_proposals():
        item = dict(prop)
        if item.get("kind") == "skill" and item.get("staged_path"):
            sp = (repo_root / str(item["staged_path"])).resolve()
            if sp.is_relative_to(staged_root) and sp.is_file():
                item["skill_preview"] = sp.read_text(encoding="utf-8")[:1500]
        pending.append(item)

    user_mem = store.read_user_memory()
    proj_mem = store.read_project_memory()

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "repo_root": str(repo_root),
        "projects": list_registered_projects(repo_root),
        "project": {
            "id": proj["id"],
            "name": proj["name"],
            "packs": cfg.data["packs"]["enabled"],
            "model_aliases": cfg.data.get("model_aliases", {}),
        },
        "tasks": tasks_summary,
        "selected_task": selected_state["task"] if selected_state else None,
        "scope_files": scope_files,
        "dag": dag_bundle,
        "verify_lanes": verify_lanes,
        "findings": findings,
        "decisions": decisions,
        "learning": {
            "user_memory": user_mem,
            "user_chars": len(user_mem),
            "user_max_chars": store.user_max_chars,
            "project_memory": proj_mem,
            "project_chars": len(proj_mem),
            "project_max_chars": store.project_max_chars,
            "pending_proposals": pending,
            "snapshots": store.list_snapshots()[:10],
        },
        "events": events[:25],
    }
