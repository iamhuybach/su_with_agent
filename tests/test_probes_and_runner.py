"""Tests for Read-Only SQL Firewall, PII Redactor, Hybrid Fabric Fallback, and Model Transports."""

from __future__ import annotations

import ast
from pathlib import Path

from agent_kit.config.defaults import fresh_defaults
from tests._compat import raises
from agent_kit.config.loader import ResolvedModel
from agent_kit.probes.connectors import run_fabric_sql_probe
from agent_kit.probes.sql_guard import (
    SqlFirewallError,
    enforce_row_limit,
    redact_payload,
    validate_readonly_sql,
)
from agent_kit.runner.transports import (
    TransportError,
    assert_repo_immutable,
    build_headless_command,
    capture_repo_snapshot,
    compose_spec_markdown,
    spec_output_schema,
)
from agent_kit.runner.workflow_gen import build_parallel_review_workflow_script


def test_readonly_sql_firewall_and_row_limits() -> None:
    assert "LIMIT 25" in enforce_row_limit("SELECT id, name FROM apps.items", max_rows=25, dialect="ansi")
    assert "SELECT TOP (25)" in enforce_row_limit("SELECT id FROM dbo.items", max_rows=25, dialect="tsql")

    # Keywords inside string literals or comments must NOT false-trigger
    safe_q = "SELECT 'DROP TABLE x' AS label -- DELETE comment\nFROM dbo.items"
    assert validate_readonly_sql(safe_q).startswith("SELECT")

    for malicious in [
        "DELETE FROM dbo.items",
        "MERGE INTO dbo.items USING src ON 1=1",
        "SELECT 1; DROP TABLE dbo.items",
        "SELECT '--' AS trick; DROP TABLE dbo.items -- '",
        "SELECT id INTO dbo.new_hack_table FROM dbo.items",
        "SELECT pg_read_file('/etc/passwd')",
        "WITH cte AS (SELECT 1) INSERT INTO dbo.items SELECT * FROM cte",
        "EXEC sp_executesql N'DROP TABLE x'",
    ]:
        with raises(SqlFirewallError):
            validate_readonly_sql(malicious)


def test_pii_and_secret_redaction() -> None:
    synthetic_secret = "synthetic" + "-runtime-value-123"
    dirty = {
        "user_email": "customer.test@example.com",
        "contact": "Call +84912345678 or Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc",
        "db_password": synthetic_secret,
    }
    clean = redact_payload(dirty)
    assert clean["user_email"] == "[REDACTED_EMAIL]"
    assert "[REDACTED_PII_NUM]" in clean["contact"]
    assert "Bearer [REDACTED_TOKEN]" in clean["contact"]
    assert clean["db_password"] == "[REDACTED_SECRET]"


def test_fabric_hybrid_probe_offline_fallback(tmp_path: Path) -> None:
    res = run_fabric_sql_probe(
        probe_id="p01_grain_check",
        sql="SELECT entity_id, COUNT(*) AS cnt FROM dbo.silver_entities GROUP BY entity_id HAVING COUNT(*) > 1",
        endpoint_env="MISSING_FABRIC_ENDPOINT",
        database_env="MISSING_FABRIC_DB",
        evidence_dir=tmp_path / "evidence",
        max_rows=50,
        fallback_mode="script",
        environment={},
    )
    assert res.status == "FALLBACK_SCRIPT_GENERATED"
    assert (tmp_path / "evidence" / "probes" / "p01_grain_check.fabric.sql").is_file()
    assert (tmp_path / "evidence" / "probes" / "p01_grain_check.pyspark.py").is_file()


def test_transports_ban_materialize_blocks_and_guard_immutability(tmp_path: Path) -> None:
    (tmp_path / "tracked.py").write_text("x = 1\n", encoding="utf-8")
    before = capture_repo_snapshot(tmp_path)
    assert_repo_immutable(tmp_path, before, "ReadOnlyCheck")

    (tmp_path / "tracked.py").write_text("x = 2\n", encoding="utf-8")
    with raises(TransportError, match="violated read-only immutability"):
        assert_repo_immutable(tmp_path, before, "ReadOnlyCheck")

    fable = ResolvedModel("architect_complex", "claude_headless", "claude-fable-5-2", "medium")
    cmd = build_headless_command(fable, Path("/usr/bin/claude"), spec_output_schema())
    assert "--model" in cmd and "claude-fable-5-2" in cmd
    assert "--tools" in cmd and "Read,Glob,Grep" in cmd

    # Rejects legacy `FILE:` / `END_FILE` materialize dumps
    with raises(TransportError, match="illegally included `FILE:`"):
        compose_spec_markdown(
            {
                "verdict": "PASS",
                "invariants": ["inv"],
                "contracts_and_boundaries": "FILE: src/a.py\nprint(1)\nEND_FILE",
                "failure_and_recovery": "retry safe natively",
                "edit_anchors": [],
                "missing_evidence_probes": [],
            },
            fable,
            tier=2,
        )


def test_parallel_review_workflow_script_compiles() -> None:
    defaults = fresh_defaults()
    assert defaults["schema_version"] == 1
    script = build_parallel_review_workflow_script(
        task_id="20261214-test",
        scope_files=["sql/a.sql"],
        specialists=[{"id": "sql-data-reviewer", "model": "pro", "reasons": ["files(sql/a.sql)"]}],
        spec_excerpt="Grain: (id)",
    )
    # Antigravity `run_workflow` allows top-level `await`; wrapping inside `async def _wf()` proves valid Python 3.11 syntax
    wrapped = "async def _wf():\n" + "\n".join("    " + ln for ln in script.splitlines())
    ast.parse(wrapped)
