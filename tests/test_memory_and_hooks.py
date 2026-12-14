"""Tests for 3-Tier Memory Store, FTS5 Episodic Search, Skill Synthesis, Rollback, and Hooks."""

from __future__ import annotations

from pathlib import Path

import yaml

from agent_kit.engine.task_store import render_context_pack
from agent_kit.engine.worktree import parse_worktree_porcelain
from agent_kit.hooks.post_tool_capture import handle_post_tool
from tests._compat import raises
from agent_kit.hooks.safety_guard import evaluate_payload
from agent_kit.hooks.session_start import build_session_injection
from agent_kit.hooks.stop_curator import handle_stop
from agent_kit.memory.curator import LearningCurator
from agent_kit.memory.miner import mine_task_history
from agent_kit.memory.store import MemoryBudgetError, MemoryStore


def test_three_tier_memory_bounds_fts5_and_rollback(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    ghome = tmp_path / "global_mem"
    repo.mkdir()

    store = MemoryStore(
        repo,
        project_id="analytics-core",
        global_home=ghome,
        user_max_chars=350,
        project_max_chars=500,
    )
    store.ensure_initialized()

    snap1 = store.append_bullet("user", "Luôn trả lời tóm tắt tiếng Việt ngắn gọn, súc tích.")
    assert snap1 != "already_present"
    assert "tiếng Việt ngắn gọn" in store.read_user_memory()

    # Enforces strict Hermes-style character cap (prevents silent prompt bloat)
    with raises(MemoryBudgetError):
        store.append_bullet("user", "x" * 400)

    # Rollback restores previous state cleanly
    store.rollback(snap1)
    assert "tiếng Việt ngắn gọn" not in store.read_user_memory()

    # Episodic SQLite FTS5 search works at zero startup token cost
    store.record_episode(
        category="bugfix",
        title="Windows UTF-8 sqlfluff fix",
        content="Pass python -X utf8 -m sqlfluff to avoid cp1252 UnicodeDecodeError on Vietnamese comments.",
        tags=["windows", "sqlfluff", "utf8"],
    )
    hits = store.search_episodes("sqlfluff cp1252")
    assert len(hits) == 1
    assert "UnicodeDecodeError" in hits[0].content


def test_closed_loop_hook_learning_and_skill_synthesis(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    ghome = tmp_path / "global_mem"
    repo.mkdir()
    (repo / "agent-kit.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "project": {"id": "p1", "name": "P1"}}),
        encoding="utf-8",
    )

    # Simulate 2 recurring verify failure -> recovery cycles captured by PostToolUse
    for _ in range(2):
        handle_post_tool(
            {
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "sqlfluff lint a.sql"}},
                "error": "UnicodeDecodeError: cp1252",
            },
            global_home=ghome,
        )
        handle_post_tool(
            {
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "python -X utf8 -m sqlfluff lint a.sql"}},
            },
            global_home=ghome,
        )

    # Stop hook mines user preference cue + recurring 2x verify recovery -> stages USER.md + SKILL.md!
    stop_out = handle_stop(
        {
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
            "lastUserInput": "Từ giờ đừng bao giờ viết code mẫu dài trong file spec nhé.",
        },
        global_home=ghome,
    )
    assert stop_out == {"decision": "allow"}

    store = MemoryStore(repo, project_id="p1", global_home=ghome)
    curator = LearningCurator(store)
    pending = curator.pending_proposals()
    kinds = {p["kind"] for p in pending}
    assert "user_memory" in kinds
    assert "skill" in kinds

    # Approving installs the synthesized SKILL.md into `.agents/skills/` and updates USER.md
    approved = curator.approve(approve_all=True)
    assert len(approved) >= 2
    installed_skills = list((repo / ".agents" / "skills").glob("*/SKILL.md"))
    assert len(installed_skills) == 1
    assert "name: fix-sqlfluff" in installed_skills[0].read_text(encoding="utf-8")

    # SessionStart hook now injects the approved personalized context in strict Antigravity protojson format
    inj = build_session_injection(repo, global_home=ghome)
    assert "injectSteps" in inj
    sys_msg = inj["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "đừng bao giờ viết code mẫu dài" in sys_msg


def test_pretooluse_safety_firewall_blocks_git_and_protected_paths(tmp_path: Path) -> None:
    protected_repo = tmp_path / "readonly_ref_repo"
    protected_repo.mkdir()
    work_repo = tmp_path / "work_repo"
    work_repo.mkdir()
    (work_repo / "agent-kit.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "project": {"id": "work", "name": "Work"},
                "safety": {"protected_read_only_paths": [str(protected_repo)]},
            }
        ),
        encoding="utf-8",
    )

    for forbidden_cmd in [
        "git push origin main",
        "git -C . push --force",
        "git.exe -C. push",
        'powershell -c "git push origin main"',
        "git reset --hard HEAD~1",
        "git commit --amend -m 'oops'",
        "Remove-Item -Path ./src -Recurse -Force",
        "ri ./src -r",
        "rd/s/q build",
        "rm -rf ./build",
    ]:
        err = evaluate_payload(
            {
                "cwd": str(work_repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": forbidden_cmd}},
            },
            "antigravity",
        )
        assert err is not None, f"Expected deny for: {forbidden_cmd}"

    # Safe commands are allowed
    assert (
        evaluate_payload(
            {
                "cwd": str(work_repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status --short"}},
            },
            "antigravity",
        )
        is None
    )

    # Writing to a protected read-only reference repository is strictly blocked
    prot_err = evaluate_payload(
        {
            "cwd": str(work_repo),
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(protected_repo / "touch.txt")},
            },
        },
        "antigravity",
    )
    assert prot_err is not None and "protected read-only path" in prot_err


def test_exit_code_capture_ttl_guards_scoped_memory_and_miner(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    ghome = tmp_path / "global_mem"
    repo.mkdir()
    (repo / "agent-kit.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "project": {"id": "demo-proj", "name": "Demo"}}),
        encoding="utf-8",
    )

    handle_post_tool(
        {
            "cwd": str(repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python -m pytest -q"}},
            "output": "Command exited with code 1\nFAILED tests/test_a.py::test_x - AssertionError: boom",
        },
        global_home=ghome,
    )
    handle_post_tool(
        {
            "cwd": str(repo),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python -m pytest -q"}},
            "output": "Command exited with code 0\n1 passed",
        },
        global_home=ghome,
    )
    obs_lines = (repo / ".ai" / "memory" / "observations.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(obs_lines) == 2
    assert "verify_recovery" in obs_lines[1]
    assert "AssertionError" in obs_lines[1]

    store = MemoryStore(repo, project_id="demo-proj", global_home=ghome)
    store.ephemeral_guards_path.parent.mkdir(parents=True, exist_ok=True)
    store.ephemeral_guards_path.write_text(
        yaml.safe_dump(
            [
                {"id": "g-active", "title": "Active freeze", "content": "Hold job", "expires_on": "2099-01-01"},
                {"id": "g-old", "title": "Expired freeze", "content": "Old", "expires_on": "2020-01-01"},
            ]
        ),
        encoding="utf-8",
    )
    active_guards = store.load_active_ephemeral_guards()
    assert [g["id"] for g in active_guards] == ["g-active"]

    inj = build_session_injection(repo, global_home=ghome)
    sys_msg = inj["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "Active freeze" in sys_msg
    assert "Expired freeze" not in sys_msg

    store.scoped_dir.mkdir(parents=True, exist_ok=True)
    (store.scoped_dir / "db.md").write_text(
        "---\ndomain: db\nglobs:\n  - 'sql/**/*.sql'\n---\n- Always add index on foreign lookup keys.\n",
        encoding="utf-8",
    )
    matched = store.match_scoped_memories(["sql/serving.sql"])
    assert len(matched) == 1 and matched[0][0] == "db"
    assert store.match_scoped_memories(["README.md"]) == []

    tdir = repo / ".ai" / "tasks" / "20261201-sample-task" / "reviews"
    tdir.mkdir(parents=True)
    (tdir / "review.json").write_text(
        '{"findings": [{"severity": "P1", "title": "Missing index on lookup key in serving table", "recommendation": "Add btree index"}]}',
        encoding="utf-8",
    )
    (tdir.parent / "decision.md").write_text("- D-01: Keep primary key deterministic.\n", encoding="utf-8")
    rep = mine_task_history(store)
    assert rep.tasks_scanned == 1
    assert rep.lessons_recorded == 1
    assert rep.decisions_extracted == 1
    hits = store.search_episodes("Missing index lookup")
    assert len(hits) >= 1


def test_per_file_proposals_harvest_pre_task_recall_metrics_and_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    ghome = tmp_path / "global_mem"
    repo.mkdir()
    store = MemoryStore(repo, project_id="demo-proj", global_home=ghome)
    curator = LearningCurator(store)

    p1 = curator.stage_proposal(
        kind="project_memory",
        title="Guard A",
        content="Use null-safe MERGE equality.",
        trigger="harvest",
    )
    assert (repo / ".ai" / "memory" / "proposals" / f"{p1['id']}.yaml").is_file()

    # Backdate proposal to verify TTL pruning archives into FTS5
    pfile = repo / ".ai" / "memory" / "proposals" / f"{p1['id']}.yaml"
    pdata = yaml.safe_load(pfile.read_text(encoding="utf-8"))
    pdata["created_at"] = "2020-01-01T00:00:00+00:00"
    pfile.write_text(yaml.safe_dump(pdata), encoding="utf-8")
    pruned = curator.prune_expired_proposals(ttl_days=14)
    assert pruned == [p1["id"]]
    assert curator.pending_proposals() == []

    store.scoped_dir.mkdir(parents=True, exist_ok=True)
    (store.scoped_dir / "sql.md").write_text(
        "---\ndomain: sql\nglobs:\n  - 'sql/**/*.sql'\n---\n- Add leading lookup key index.\n",
        encoding="utf-8",
    )
    tdir = repo / ".ai" / "tasks" / "20261214-demo"
    tdir.mkdir(parents=True)
    state = {
        "task": {"id": "20261214-demo", "title": "Fix serving SQL index", "tier_label": "Tier 1", "status": "ready_to_commit"},
        "classification": {"risk_level": "medium"},
        "scope": {"files": ["sql/serving.sql"]},
        "gates": {"local_verify": "pass", "specialist_review": "pass"},
        "decisions": [{"id": "D-01", "topic": "Index", "decision": "Index lookup key", "approved_by": "user"}],
        "findings": [
            {
                "id": "SQL-01",
                "severity": "P1",
                "source": "parallel_specialists",
                "file": "sql/serving.sql",
                "summary": "Missing primary index on lookup key causes full table scan",
                "disposition": "fixed",
                "note": "Added btree index on lookup key",
            }
        ],
        "summary": {"next_action": "Commit"},
    }
    hres = curator.harvest_task_lessons(tdir, state)
    assert hres["lessons_recorded"] == 1
    assert len(hres["proposals_staged"]) == 1

    ctx = render_context_pack(tdir, state, store=store)
    assert "Scoped Domain Gotchas (Auto-Recalled)" in ctx
    assert "Add leading lookup key index" in ctx
    assert "Historical Sharp Edges (FTS5 Auto-Recalled)" in ctx

    metrics = curator.compute_learning_metrics()
    assert metrics["total_lessons"] == 1
    assert metrics["p0_p1_lessons"] == 1
    assert metrics["scoped_memory_files"] == 1

    wts = parse_worktree_porcelain(
        "worktree /repo\nHEAD abcdef1234567890\nbranch refs/heads/main\n\n"
        "worktree /repo-wt-a\nHEAD 1111222233334444\nbranch refs/heads/task/a\n"
    )
    assert len(wts) == 2 and wts[1].branch == "task/a"


def test_fresh_machine_auto_hydrates_fts5_from_repo_jsonl(tmp_path: Path) -> None:
    repo = tmp_path / "cloned_repo"
    mem_dir = repo / ".ai" / "memory"
    mem_dir.mkdir(parents=True)
    (mem_dir / "ledger.jsonl").write_text(
        '{"episode_id": "ep-remote000001", "project_id": "multi-host", "category": "historical_decision", '
        '"title": "Use text[] ANY", "content": "Always bind text[] with = ANY instead of array contains.", '
        '"tags": ["postgres"], "created_at": "2026-12-14T00:00:00+00:00"}\n',
        encoding="utf-8",
    )
    (mem_dir / "lessons.jsonl").write_text(
        '{"lesson_id": "les-remote000001", "project_id": "multi-host", "pattern_key": "merge_null_safe", '
        '"domain": "data_pipeline", "severity": "P0", "symptom": "Plain equals duplicates rows on null key", '
        '"root_cause": "Delta MERGE ON", "fix_pattern": "Use null-safe <=> equality", '
        '"source_task": "20261203-demo", "created_at": "2026-12-14T00:00:00+00:00"}\n',
        encoding="utf-8",
    )

    fresh_home = tmp_path / "machine_b_home"
    store_b = MemoryStore(repo, project_id="multi-host", global_home=fresh_home)
    hits_ledger = store_b.search_episodes("text[] ANY", project_only=True)
    hits_lesson = store_b.search_episodes("null-safe equality", project_only=True)
    assert len(hits_ledger) == 1 and hits_ledger[0].episode_id == "ep-remote000001"
    assert len(hits_lesson) == 1 and "Delta MERGE ON" in hits_lesson[0].content
    # Second sync is a fast-path no-op (zero duplicates)
    assert store_b.sync_project_jsonl_to_fts() == 0
