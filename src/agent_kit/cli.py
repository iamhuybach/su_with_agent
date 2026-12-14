"""Command-Line Interface (`ak` / `python -m agent_kit`)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from agent_kit import __version__
from agent_kit.config.loader import ConfigError, load_config
from agent_kit.engine.classifier import classify_change
from agent_kit.engine.slicer import SlicerError, render_show, render_toc
from agent_kit.engine.task_store import (
    TaskError,
    add_decision,
    create_task,
    invalidate_verification_gates,
    load_task,
    open_blocking_findings,
    record_findings,
    render_closeout,
    render_context_pack,
    resolve_finding,
    save_task,
)
from agent_kit.engine.verify import run_verify
from agent_kit.engine.worktree import WorktreeError, create_worktree, list_worktrees, remove_worktree
from agent_kit.install.installer import (
    InstallError,
    init_project,
    install_global_plugins,
    link_shared_plugins,
    run_doctor,
    vendor_self_contained,
)
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.miner import mine_task_history
from agent_kit.memory.store import MemoryBudgetError, MemoryStore
from agent_kit.probes.connectors import run_probe_from_config
from agent_kit.probes.sql_guard import SqlFirewallError
from agent_kit.runner.transports import (
    TransportError,
    compute_file_hashes,
    run_adversarial_risk_gate,
    run_spec_gate,
)
from agent_kit.runner.workflow_gen import build_parallel_review_workflow_script
from agent_kit.telemetry.events import emit_event, register_project
from agent_kit.ui.mcp_server import main as run_mcp_app_stdio
from agent_kit.ui.web_server import run_web_dashboard


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ak",
        description="Agent Kit: Adaptive 3-Tier Multi-Project AI Harness",
    )
    parser.add_argument("--version", action="version", version=f"ak {__version__}")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Target repository root")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # init / link / vendor / install-global / doctor
    p_init = sub.add_parser("init", help="Bootstrap agent-kit.yaml and .ai/memory")
    p_init.add_argument("--id", required=True, help="Kebab-case project identifier")
    p_init.add_argument("--name", required=True, help="Human-readable project name")
    p_init.add_argument("--packs", nargs="*", default=["ak-pack-data-eng", "ak-pack-backend-jvm"])
    p_init.add_argument("--force", action="store_true")

    p_link = sub.add_parser("link", help="Link shared Antigravity plugins cleanly into target repo")
    p_link.add_argument("--dry-run", action="store_true")
    p_link.add_argument("--force", action="store_true")
    p_link.add_argument("--no-claude-shim", action="store_true")
    p_link.add_argument(
        "--local-source",
        action="store_true",
        help="Point .agents/plugins.json to this machine's local kit plugins/ checkout instead of portable ~/.gemini/config/plugins",
    )

    p_vendor = sub.add_parser("vendor", help="Vendor self-contained plugins & runtime into target repo")
    p_vendor.add_argument("--dry-run", action="store_true")
    p_vendor.add_argument("--force", action="store_true")

    sub.add_parser("install-global", help="Sync shipped plugins into ~/.gemini/config/plugins/")
    sub.add_parser("doctor", help="Validate config, aliases, plugins, and memory budgets")

    p_ui = sub.add_parser("ui", help="Launch live multi-project Mission Control Web Dashboard")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)
    p_ui.add_argument("--open-browser", action="store_true")

    sub.add_parser("mcp-app", help="Run stdio MCP App server for Antigravity Mission Control pane")

    # classify
    p_cls = sub.add_parser("classify", help="Classify change into Tier 0, Tier 1, or Tier 2")
    p_cls.add_argument("--files", nargs="+", required=True)
    p_cls.add_argument("--signals", nargs="*", default=[])
    p_cls.add_argument("--no-behavior-change", action="store_true")
    p_cls.add_argument("--design-needed", action="store_true")
    p_cls.add_argument("--risk", choices=["low", "medium", "high", "critical"])

    # task lifecycle
    p_task = sub.add_parser("task", help="Manage structured Tier 1 / Tier 2 tasks")
    task_sub = p_task.add_subparsers(dest="task_cmd", required=True)

    p_tnew = task_sub.add_parser("new", help="Create a new structured task.yaml")
    p_tnew.add_argument("slug")
    p_tnew.add_argument("--title", required=True)
    p_tnew.add_argument("--files", nargs="+", required=True)
    p_tnew.add_argument("--signals", nargs="*", default=[])
    p_tnew.add_argument("--risk", choices=["low", "medium", "high", "critical"])

    p_tstat = task_sub.add_parser("status", help="Transition task status")
    p_tstat.add_argument("task_id")
    p_tstat.add_argument("new_status")

    p_tdec = task_sub.add_parser("decision", help="Record a structured decision")
    p_tdec.add_argument("task_id")
    p_tdec.add_argument("--id", required=True)
    p_tdec.add_argument("--topic", required=True)
    p_tdec.add_argument("--summary", required=True)
    p_tdec.add_argument("--by", default="user")

    p_tfind = task_sub.add_parser("resolve-finding", help="Resolve an open review finding")
    p_tfind.add_argument("task_id")
    p_tfind.add_argument("--id", required=True)
    p_tfind.add_argument("--disposition", required=True)
    p_tfind.add_argument("--note", required=True)
    p_tfind.add_argument("--by-user", action="store_true")

    # context / toc / show / closeout
    p_ctx = sub.add_parser("context", help="Print compact LLM task context digest")
    p_ctx.add_argument("task_id")

    p_toc = sub.add_parser("toc", help="Table of contents for .md, .ipynb, .py, .sql, .java")
    p_toc.add_argument("path", type=Path)

    p_show = sub.add_parser("show", help="Extract surgical anchor/cell slice")
    p_show.add_argument("path", type=Path)
    p_show.add_argument("anchor")
    p_show.add_argument("--max-lines", type=int, default=250)

    p_close = sub.add_parser("closeout", help="Render Vietnamese operator turn closeout")
    p_close.add_argument("task_id")

    # verify
    p_ver = sub.add_parser("verify", help="Run deterministic local verification lanes")
    p_ver.add_argument("--files", nargs="*")
    p_ver.add_argument("--task", help="Update task.yaml local_verify gate on strict pass")
    p_ver.add_argument("--diagnostic", action="store_true")

    # probe
    p_prb = sub.add_parser("probe", help="Execute hybrid read-only evidence probe")
    p_prb.add_argument("source")
    p_prb.add_argument("--id", required=True)
    p_prb.add_argument("--query", required=True)
    p_prb.add_argument("--task", help="Task ID for storing evidence artifacts")

    # route
    p_rt = sub.add_parser("route", help="Show specialist reviewer routing & emit parallel workflow")
    p_rt.add_argument("task_id")
    p_rt.add_argument("--emit-workflow", action="store_true")

    # gate
    p_gate = sub.add_parser("gate", help="Run cross-model spec/risk gates or ingest parallel review")
    gate_sub = p_gate.add_subparsers(dest="gate_cmd", required=True)

    p_gspec = gate_sub.add_parser("spec", help="Run Claude Opus (Tier 1) or Fable (Tier 2) spec gate")
    p_gspec.add_argument("task_id")

    p_grisk = gate_sub.add_parser("risk", help="Run Tier 2 Cross-Model Adversarial Risk Gate")
    p_grisk.add_argument("task_id")

    p_ging = gate_sub.add_parser("ingest-review", help="Ingest parallel specialist review JSON output")
    p_ging.add_argument("task_id")
    p_ging.add_argument("--input", type=Path, required=True)

    p_grun = gate_sub.add_parser("runtime", help="Record runtime verification gate result")
    p_grun.add_argument("task_id")
    p_grun.add_argument("--verdict", choices=["pass", "fix_required"], required=True)
    p_grun.add_argument("--note", required=True)

    # learn & memory
    p_lrn = sub.add_parser("learn", help="Manage closed-loop self-learning proposals")
    lrn_sub = p_lrn.add_subparsers(dest="learn_cmd", required=True)
    lrn_sub.add_parser("list", help="List pending memory & skill proposals")

    p_lstage = lrn_sub.add_parser("stage", help="Stage a new memory or skill proposal")
    p_lstage.add_argument("--kind", choices=["user_memory", "project_memory"], required=True)
    p_lstage.add_argument("--title", required=True)
    p_lstage.add_argument("--content", required=True)

    p_lapp = lrn_sub.add_parser("approve", help="Approve pending learning proposal(s)")
    p_lapp.add_argument("proposal_id", nargs="?")
    p_lapp.add_argument("--all", action="store_true")

    p_lrej = lrn_sub.add_parser("reject", help="Reject a pending proposal")
    p_lrej.add_argument("proposal_id")

    p_lmine = lrn_sub.add_parser("mine-history", help="Mine historical .ai/tasks reviews and decisions into FTS5 lessons")
    p_lmine.add_argument("--tasks-dir", type=Path, default=None)
    p_lmine.add_argument("--dry-run", action="store_true")

    p_lharv = lrn_sub.add_parser("harvest", help="Harvest lessons and proposals from a task directory")
    p_lharv.add_argument("task_id")

    lrn_sub.add_parser("metrics", help="Print closed-loop learning metrics")

    p_lprune = lrn_sub.add_parser("prune-stale", help="Archive pending proposals older than TTL days")
    p_lprune.add_argument("--ttl-days", type=int, default=None)

    p_wt = sub.add_parser("worktree", help="Manage isolated git worktrees for parallel tasks")
    wt_sub = p_wt.add_subparsers(dest="wt_cmd", required=True)
    wt_sub.add_parser("list", help="List active git worktrees")
    p_wt_start = wt_sub.add_parser("start", help="Create an isolated sibling worktree for a task")
    p_wt_start.add_argument("slug")
    p_wt_start.add_argument("--base", default="HEAD")
    p_wt_rm = wt_sub.add_parser("remove", help="Safely remove a clean task worktree")
    p_wt_rm.add_argument("slug")

    p_mem = sub.add_parser("memory", help="Inspect, search, or rollback 3-tier memory")
    mem_sub = p_mem.add_subparsers(dest="mem_cmd", required=True)
    mem_sub.add_parser("show", help="Display current USER.md and PROJECT_MEMORY.md")

    p_msearch = mem_sub.add_parser("search", help="Search episodic FTS5 vault")
    p_msearch.add_argument("query")
    p_msearch.add_argument("--project-only", action="store_true")

    p_mscoped = mem_sub.add_parser("scoped", help="Match path-scoped gotchas for given file paths")
    p_mscoped.add_argument("--files", nargs="+", required=True)

    p_mroll = mem_sub.add_parser("rollback", help="Rollback memory files to snapshot")
    p_mroll.add_argument("--snapshot")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = args.repo.resolve()

    try:
        if args.cmd == "init":
            path = init_project(
                repo, project_id=args.id, project_name=args.name, packs=args.packs, force=args.force
            )
            register_project(repo, args.id, args.name)
            emit_event(repo, event_type="project_initialized", status="pass")
            print(f"Initialized {path}")
            return 0

        if args.cmd == "ui":
            run_web_dashboard(repo, host=args.host, port=args.port, open_browser=args.open_browser)
            return 0

        if args.cmd == "mcp-app":
            return run_mcp_app_stdio()

        if args.cmd == "link":
            rep = link_shared_plugins(
                repo,
                use_local_source=args.local_source,
                include_claude_shim=not args.no_claude_shim,
                dry_run=args.dry_run,
                force=args.force,
            )
            for w in rep.writes:
                print(f"[{w.action.upper()}] {w.rel_path}")
            return 0

        if args.cmd == "vendor":
            rep = vendor_self_contained(repo, dry_run=args.dry_run, force=args.force)
            changed = [w for w in rep.writes if w.action != "unchanged"]
            print(f"Vendor ({'dry-run' if rep.dry_run else 'applied'}): {len(changed)} changed / {len(rep.writes)} managed files.")
            return 0

        if args.cmd == "install-global":
            installed = install_global_plugins()
            for p in installed:
                print(f"[INSTALLED] {p}")
            return 0

        if args.cmd == "doctor":
            ok, msgs = run_doctor(repo)
            print("\n".join(msgs))
            return 0 if ok else 1

        if args.cmd == "toc":
            target = args.path if args.path.is_absolute() else (repo / args.path)
            print(render_toc(target))
            return 0

        if args.cmd == "show":
            target = args.path if args.path.is_absolute() else (repo / args.path)
            print(render_show(target, args.anchor, max_lines=args.max_lines))
            return 0

        cfg = load_config(repo)
        register_project(repo, cfg.data["project"]["id"], cfg.data["project"]["name"])
        mem_cfg = cfg.data.get("memory", {})
        store = MemoryStore(
            repo,
            project_id=cfg.data["project"]["id"],
            user_max_chars=int(mem_cfg.get("user_max_chars", 1500)),
            project_max_chars=int(mem_cfg.get("project_max_chars", 2500)),
        )
        curator = LearningCurator(
            store,
            require_approval=bool(mem_cfg.get("require_approval", True)),
            skill_synthesis_min_occurrences=int(mem_cfg.get("skill_synthesis_min_occurrences", 2)),
        )

        if args.cmd == "classify":
            res = classify_change(
                cfg,
                files=args.files,
                signals=args.signals,
                behavior_change=not args.no_behavior_change,
                design_needed=True if args.design_needed else None,
                explicit_risk=args.risk,
            )
            out = {
                "tier": res.tier,
                "tier_label": res.tier_label,
                "risk_level": res.risk_level,
                "evidence_required": res.evidence_required,
                "spec_required": res.spec_required,
                "architect_model": res.architect_model.model if res.architect_model else None,
                "adversarial_gate_model": res.adversarial_model.model if res.adversarial_model else None,
                "specialists": [r.id for r in res.routed_reviewers],
                "rationale": list(res.rationale),
            }
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0

        if args.cmd == "task":
            if args.task_cmd == "new":
                t0 = time.perf_counter()
                tdir, state, cls = create_task(
                    cfg,
                    slug=args.slug,
                    title=args.title,
                    files=args.files,
                    signals=args.signals,
                    explicit_risk=args.risk,
                )
                emit_event(
                    repo,
                    event_type="task_created",
                    task_id=state["task"]["id"],
                    status="pass",
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                    details={"tier": cls.tier, "risk": cls.risk_level},
                )
                print(f"Created {state['task']['id']} [{cls.tier_label}] at {tdir}")
                return 0
            if args.task_cmd == "status":
                tdir, state = load_task(repo, args.task_id)
                if args.new_status == "implementing":
                    invalidate_verification_gates(state)
                state["task"]["status"] = args.new_status
                save_task(tdir, state)
                print(f"{args.task_id} -> {args.new_status}")
                return 0
            if args.task_cmd == "decision":
                tdir, state = load_task(repo, args.task_id)
                add_decision(
                    state,
                    decision_id=args.id,
                    topic=args.topic,
                    summary_vi=args.summary,
                    approved_by=args.by,
                )
                save_task(tdir, state)
                print(f"Recorded decision {args.id}")
                return 0
            if args.task_cmd == "resolve-finding":
                tdir, state = load_task(repo, args.task_id)
                resolve_finding(
                    state,
                    finding_id=args.id,
                    disposition=args.disposition,
                    note=args.note,
                    by_user=args.by_user,
                )
                if args.disposition == "rejected-false-positive":
                    curator.record_observation(
                        "false_positive_finding",
                        {"finding_id": args.id, "summary": args.note},
                    )
                save_task(tdir, state)
                print(f"Updated finding {args.id} -> {args.disposition}")
                return 0

        if args.cmd == "context":
            tdir, state = load_task(repo, args.task_id)
            print(render_context_pack(tdir, state, store=store))
            return 0

        if args.cmd == "closeout":
            tdir, state = load_task(repo, args.task_id)
            if state.get("task", {}).get("status") in {"ready_to_commit", "done"} or state.get("findings"):
                curator.harvest_task_lessons(tdir, state)
            print(
                render_closeout(
                    cfg,
                    state,
                    pending_proposals_count=len(curator.pending_proposals()),
                )
            )
            return 0

        if args.cmd == "verify":
            t0 = time.perf_counter()
            if args.task:
                if args.files:
                    raise TaskError("Cannot narrow scope with `--files` when `--task` is provided.")
                _, tstate = load_task(repo, args.task)
                scoped = tstate["scope"]["files"]
                report = run_verify(cfg, files=scoped, diagnostic=args.diagnostic, require_files_exist=True)
            else:
                scoped = args.files
                report = run_verify(cfg, files=scoped, diagnostic=args.diagnostic)
            dur_ms = int((time.perf_counter() - t0) * 1000)
            lanes_dump = [
                {
                    "name": item.name,
                    "status": item.status,
                    "files_checked": item.files_checked,
                    "detail": item.detail,
                }
                for item in report.outcomes
            ]
            for item in report.outcomes:
                print(f"[{item.status}] {item.name} ({item.files_checked} files): {item.detail}")

            ai_dir = repo / ".ai"
            ai_dir.mkdir(parents=True, exist_ok=True)
            (ai_dir / "last_verify.json").write_text(
                json.dumps({"passed": report.passed, "gate_eligible": report.gate_eligible, "lanes": lanes_dump}, indent=2) + "\n",
                encoding="utf-8",
            )
            if args.task:
                tdir, tstate = load_task(repo, args.task)
                tstate["last_verify"] = {
                    "passed": report.passed,
                    "gate_eligible": report.gate_eligible,
                    "duration_ms": dur_ms,
                    "lanes": lanes_dump,
                    "scope_hashes": compute_file_hashes(repo, tstate["scope"]["files"]),
                }
                if report.gate_eligible:
                    tstate["gates"]["local_verify"] = "pass"
                    save_task(tdir, tstate)
                else:
                    invalidate_verification_gates(
                        tstate,
                        verify_state="fix_required" if not report.passed else "pending",
                    )
                    save_task(tdir, tstate)
            emit_event(
                repo,
                event_type="verify_run",
                task_id=args.task or "",
                status="pass" if report.gate_eligible else ("diagnostic" if report.passed else "fix_required"),
                duration_ms=dur_ms,
                details={"lanes": len(lanes_dump)},
            )
            return 0 if report.passed else 1

        if args.cmd == "probe":
            ev_dir = (
                (load_task(repo, args.task)[0] / "evidence")
                if args.task
                else (repo / ".ai" / "evidence")
            )
            res = run_probe_from_config(
                cfg,
                source_name=args.source,
                probe_id=args.id,
                query_or_target=args.query,
                evidence_dir=ev_dir,
            )
            print(f"[{res.status}] {res.probe_id} ({res.source}): {res.message} -> {res.artifact_path}")
            if args.task and res.status == "EXECUTED":
                tdir, tstate = load_task(repo, args.task)
                tstate["gates"]["evidence"] = "pass"
                if tstate["task"]["status"] == "waiting_evidence":
                    tstate["task"]["status"] = (
                        "waiting_spec" if tstate["gates"]["spec"] == "pending" else "implementing"
                    )
                save_task(tdir, tstate)
            return 0 if res.status != "ERROR" else 1

        if args.cmd == "route":
            tdir, state = load_task(repo, args.task_id)
            specialists = state["review_plan"]["specialists"]
            if args.emit_workflow:
                spec_txt = (tdir / "spec.md").read_text(encoding="utf-8") if (tdir / "spec.md").is_file() else ""
                script = build_parallel_review_workflow_script(
                    task_id=args.task_id,
                    scope_files=state["scope"]["files"],
                    specialists=specialists,
                    spec_excerpt=spec_txt,
                )
                wf_path = tdir / "reviews" / "parallel_review_workflow.py"
                wf_path.write_text(script, encoding="utf-8")
                print(wf_path)
            else:
                print(json.dumps(specialists, indent=2, ensure_ascii=False))
            return 0

        if args.cmd == "gate":
            tdir, state = load_task(repo, args.task_id)
            if args.gate_cmd == "spec":
                if state["gates"].get("evidence") not in {"pass", "not_required"}:
                    raise TaskError("Cannot run `ak gate spec` while `gates.evidence` is unmet.")
                t0 = time.perf_counter()
                tier = int(state["task"]["tier"])
                prompt = render_context_pack(tdir, state, store=store)
                sres = run_spec_gate(cfg, tier=max(1, tier), prompt=prompt)
                dur_ms = int((time.perf_counter() - t0) * 1000)
                (tdir / "spec.md").write_text(sres.spec_markdown, encoding="utf-8")
                if "architect" in state["models"]:
                    state["models"]["architect"]["actual"] = sres.model_used
                state["gates"]["spec"] = "pass" if sres.verdict == "PASS" else "evidence_required"
                state["task"]["status"] = "implementing" if sres.verdict == "PASS" else "waiting_evidence"
                save_task(tdir, state)
                emit_event(
                    repo,
                    event_type="spec_gate",
                    task_id=args.task_id,
                    model=sres.model_used,
                    effort=sres.effort_used,
                    status=state["gates"]["spec"],
                    duration_ms=dur_ms,
                )
                print(f"[SPEC {sres.verdict}] model={sres.model_used} -> {tdir / 'spec.md'}")
                return 0

            if args.gate_cmd == "ingest-review":
                if state["gates"].get("evidence") not in {"pass", "not_required"} or state["gates"].get("spec") not in {"pass", "not_required"}:
                    raise TaskError("Upstream `evidence` and `spec` gates must pass before specialist review.")
                if state["gates"].get("local_verify") != "pass":
                    raise TaskError(
                        "Cannot ingest specialist review before `ak verify --task <id>` passes (`gates.local_verify != pass`)."
                    )
                recorded_hashes = state.get("last_verify", {}).get("scope_hashes")
                if recorded_hashes and recorded_hashes != compute_file_hashes(repo, state["scope"]["files"]):
                    invalidate_verification_gates(state)
                    save_task(tdir, state)
                    raise TaskError("Scoped files changed since last `ak verify`; re-run `ak verify --task <id>` first.")

                try:
                    payload = json.loads(args.input.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise TaskError(f"Failed to read review JSON {args.input}: {exc}") from exc
                if not isinstance(payload, dict):
                    raise TaskError("Review payload must be a JSON object.")
                verdict = payload.get("verdict")
                if verdict not in {"PASS", "FIX_REQUIRED", "EVIDENCE_REQUIRED", "USER_DECISION"}:
                    raise TaskError(f"Invalid review verdict {verdict!r}.")
                if state["review_plan"].get("specialists") and "specialists_run" in payload and not payload.get("specialists_run"):
                    raise TaskError("Review payload reported empty `specialists_run` despite required specialists.")

                record_findings(state, payload.get("findings", []), source="parallel_specialists")
                state["review_plan"]["round"] = int(state["review_plan"].get("round", 0)) + 1
                blocking = open_blocking_findings(state)
                if verdict == "EVIDENCE_REQUIRED":
                    state["gates"]["specialist_review"] = "evidence_required"
                    state["task"]["status"] = "waiting_evidence"
                elif verdict == "USER_DECISION":
                    state["gates"]["specialist_review"] = "user_decision"
                    state["task"]["status"] = "user_decision"
                elif verdict == "FIX_REQUIRED" or blocking:
                    invalidate_verification_gates(state)
                    state["gates"]["specialist_review"] = "fix_required"
                    if state["review_plan"]["round"] >= int(state["review_plan"].get("max_rounds", 2)):
                        state["task"]["status"] = "user_decision"
                    else:
                        state["task"]["status"] = "implementing"
                else:
                    state["gates"]["specialist_review"] = "pass"
                    if state["gates"]["adversarial_risk_gate"] == "not_required":
                        state["task"]["status"] = (
                            "waiting_runtime" if state["gates"]["runtime"] == "pending" else "ready_to_commit"
                        )
                save_task(tdir, state)
                emit_event(
                    repo,
                    event_type="specialist_review",
                    task_id=args.task_id,
                    actor="parallel_subagents",
                    status=state["gates"]["specialist_review"],
                    details={"blocking": len(blocking), "round": state["review_plan"]["round"]},
                )
                print(f"Ingested specialist review: gate={state['gates']['specialist_review']}, blocking={len(blocking)}")
                return 0

            if args.gate_cmd == "risk":
                if state["gates"].get("evidence") not in {"pass", "not_required"} or state["gates"].get("spec") not in {"pass", "not_required"}:
                    raise TaskError("Upstream `evidence` and `spec` gates must pass before Adversarial Risk Gate.")
                if state["gates"].get("local_verify") != "pass" or state["gates"].get("specialist_review") not in {"pass", "not_required"}:
                    raise TaskError(
                        "Cannot run Adversarial Risk Gate before `local_verify` and `specialist_review` both pass."
                    )
                recorded_hashes = state.get("last_verify", {}).get("scope_hashes")
                if recorded_hashes and recorded_hashes != compute_file_hashes(repo, state["scope"]["files"]):
                    invalidate_verification_gates(state)
                    save_task(tdir, state)
                    raise TaskError("Scoped files changed since last `ak verify`; re-run `ak verify --task <id>` first.")

                t0 = time.perf_counter()
                prompt = render_context_pack(tdir, state, store=store)
                rres = run_adversarial_risk_gate(
                    cfg, prompt=prompt, scoped_files=state["scope"]["files"]
                )
                dur_ms = int((time.perf_counter() - t0) * 1000)
                (tdir / "reviews" / "adversarial-risk.md").write_text(rres.report_markdown, encoding="utf-8")
                (tdir / "reviews" / "adversarial-risk.json").write_text(
                    json.dumps(
                        {
                            "verdict": rres.verdict,
                            "model": rres.model_used,
                            "effort": rres.effort_used,
                            "findings": list(rres.findings),
                            "file_hashes": rres.file_hashes,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                record_findings(state, list(rres.findings), source="adversarial_risk_gate")
                if "adversarial_risk_gate" in state["models"]:
                    state["models"]["adversarial_risk_gate"]["actual"] = rres.model_used
                blocking = open_blocking_findings(state)
                if rres.verdict == "PASS" and not blocking:
                    state["gates"]["adversarial_risk_gate"] = "pass"
                    state["task"]["status"] = (
                        "waiting_runtime" if state["gates"]["runtime"] == "pending" else "ready_to_commit"
                    )
                elif rres.verdict == "EVIDENCE_REQUIRED":
                    state["gates"]["adversarial_risk_gate"] = "evidence_required"
                    state["task"]["status"] = "waiting_evidence"
                elif rres.verdict == "USER_DECISION":
                    state["gates"]["adversarial_risk_gate"] = "user_decision"
                    state["task"]["status"] = "user_decision"
                else:
                    invalidate_verification_gates(state)
                    state["gates"]["adversarial_risk_gate"] = "fix_required"
                    state["task"]["status"] = "implementing"
                save_task(tdir, state)
                emit_event(
                    repo,
                    event_type="adversarial_risk_gate",
                    task_id=args.task_id,
                    model=rres.model_used,
                    effort=rres.effort_used,
                    status=state["gates"]["adversarial_risk_gate"],
                    duration_ms=dur_ms,
                    details={"blocking": len(blocking)},
                )
                print(f"[RISK GATE {rres.verdict}] model={rres.model_used} blocking={len(blocking)}")
                return 0

            if args.gate_cmd == "runtime":
                if (
                    state["gates"].get("local_verify") != "pass"
                    or state["gates"].get("specialist_review") not in {"pass", "not_required"}
                    or state["gates"].get("adversarial_risk_gate") not in {"pass", "not_required"}
                    or open_blocking_findings(state)
                ):
                    raise TaskError("All verification and review gates must pass with 0 blocking findings before runtime gate.")
                if args.verdict == "pass":
                    state["gates"]["runtime"] = "pass"
                    state["task"]["status"] = "ready_to_commit"
                else:
                    invalidate_verification_gates(state)
                    state["gates"]["runtime"] = "fix_required"
                    state["task"]["status"] = "implementing"
                add_decision(
                    state,
                    decision_id=f"RUNTIME-{state['review_plan'].get('round', 1)}",
                    topic="Kết quả kiểm chứng Runtime",
                    summary_vi=args.note,
                    approved_by="user",
                )
                save_task(tdir, state)
                if args.verdict == "pass":
                    curator.harvest_task_lessons(tdir, state)
                emit_event(repo, event_type="runtime_gate", task_id=args.task_id, status=args.verdict)
                print(f"[RUNTIME {args.verdict.upper()}] -> {state['task']['status']}")
                return 0

        if args.cmd == "learn":
            if args.learn_cmd == "list":
                pending = curator.pending_proposals()
                if not pending:
                    print("Không có đề xuất học hỏi nào đang chờ duyệt.")
                for p in pending:
                    print(f"- [{p['id']}] ({p['kind']}) {p['title']}: {p['content']}")
                return 0
            if args.learn_cmd == "stage":
                prop = curator.stage_proposal(
                    kind=args.kind, title=args.title, content=args.content, trigger="cli_manual"
                )
                print(f"Staged {prop['id']} ({prop['status']})")
                return 0
            if args.learn_cmd == "approve":
                ids = curator.approve(args.proposal_id, approve_all=args.all)
                print(f"Approved: {ids}")
                return 0
            if args.learn_cmd == "reject":
                curator.reject(args.proposal_id)
                print(f"Rejected {args.proposal_id}")
                return 0
            if args.learn_cmd == "mine-history":
                rep = mine_task_history(
                    store,
                    tasks_root=args.tasks_dir,
                    record_to_store=not args.dry_run,
                )
                print(
                    json.dumps(
                        {
                            "tasks_scanned": rep.tasks_scanned,
                            "reviews_scanned": rep.reviews_scanned,
                            "findings_extracted": rep.findings_extracted,
                            "decisions_extracted": rep.decisions_extracted,
                            "lessons_recorded": rep.lessons_recorded,
                            "severity_counts": rep.severity_counts,
                            "cluster_counts": rep.cluster_counts,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                )
                return 0
            if args.learn_cmd == "harvest":
                tdir, state = load_task(repo, args.task_id)
                res = curator.harvest_task_lessons(tdir, state)
                print(json.dumps(res, indent=2, ensure_ascii=False))
                return 0
            if args.learn_cmd == "metrics":
                print(json.dumps(curator.compute_learning_metrics(), indent=2, ensure_ascii=False))
                return 0
            if args.learn_cmd == "prune-stale":
                ttl = args.ttl_days if args.ttl_days is not None else int(mem_cfg.get("proposal_ttl_days", 14))
                archived = curator.prune_expired_proposals(ttl_days=ttl)
                print(json.dumps({"archived_ids": archived, "ttl_days": ttl}, indent=2))
                return 0

        if args.cmd == "worktree":
            if args.wt_cmd == "list":
                for wt in list_worktrees(repo):
                    print(f"- {wt.branch:30s} {wt.head} {wt.path}")
                return 0
            if args.wt_cmd == "start":
                path = create_worktree(repo, args.slug, base_ref=args.base)
                print(f"Created worktree: {path}")
                return 0
            if args.wt_cmd == "remove":
                path = remove_worktree(repo, args.slug)
                print(f"Removed worktree: {path}")
                return 0

        if args.cmd == "memory":
            if args.mem_cmd == "show":
                print("=== USER.md ===\n" + store.read_user_memory())
                print("\n=== PROJECT_MEMORY.md ===\n" + store.read_project_memory())
                return 0
            if args.mem_cmd == "search":
                hits = store.search_episodes(args.query, project_only=args.project_only)
                for h in hits:
                    print(f"[{h.episode_id}] ({h.project_id}/{h.category}) {h.title}: {h.content}")
                if not hits:
                    print("No matching historical episodes.")
                return 0
            if args.mem_cmd == "scoped":
                matches = store.match_scoped_memories(args.files)
                for domain, body in matches:
                    print(f"=== SCOPED: {domain} ===\n{body}\n")
                if not matches:
                    print("No matching scoped memories.")
                return 0
            if args.mem_cmd == "rollback":
                restored = store.rollback(args.snapshot)
                print(f"Restored memory snapshot: {restored}")
                return 0

        return 0
    except (
        ConfigError,
        TaskError,
        SlicerError,
        SqlFirewallError,
        InstallError,
        TransportError,
        WorktreeError,
        MemoryBudgetError,
        FileNotFoundError,
        ValueError,
        KeyError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
