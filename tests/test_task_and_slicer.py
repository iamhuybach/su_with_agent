"""Tests for structured task.yaml invariants, bilingual closeouts, and multi-language slicer."""

from __future__ import annotations

import json
from pathlib import Path

from agent_kit.config.loader import load_config
from agent_kit.engine.slicer import render_show, render_toc
from tests._compat import raises
from agent_kit.engine.task_store import (
    TaskError,
    add_decision,
    create_task,
    record_findings,
    render_closeout,
    resolve_finding,
    save_task,
)


def test_task_invariants_and_vietnamese_closeout(tmp_path: Path) -> None:
    cfg = load_config(tmp_path)
    tdir, state, _ = create_task(
        cfg,
        slug="fix-merge-watermark",
        title="Ensure watermark updates after target commit",
        files=["notebooks/batch.ipynb"],
        signals=["data_model_change", "idempotency"],
        date_prefix="20261214",
    )
    assert state["task"]["id"] == "20261214-fix-merge-watermark"
    assert state["task"]["tier"] == 2
    assert state["task"]["status"] == "waiting_evidence"

    # Pass upstream evidence/spec + Gate 1 (local_verify), then inject a P1 finding -> must block specialist_review = pass
    state["gates"]["evidence"] = "pass"
    state["gates"]["spec"] = "pass"
    state["gates"]["local_verify"] = "pass"
    record_findings(
        state,
        [{"id": "STATE-01", "severity": "P1", "file": "notebooks/batch.ipynb", "summary": "Non-atomic watermark update"}],
        source="state-correctness-reviewer",
    )
    state["gates"]["specialist_review"] = "pass"
    with raises(TaskError, match="cannot be 'pass' while P0/P1 findings remain open"):
        save_task(tdir, state)

    state["gates"]["specialist_review"] = "fix_required"
    # Agent cannot unilaterally mark `accepted-risk` without `by_user=True`
    with raises(TaskError, match="Only the user"):
        resolve_finding(state, finding_id="STATE-01", disposition="accepted-risk", note="skip", by_user=False)

    resolve_finding(state, finding_id="STATE-01", disposition="fixed", note="Moved commit boundary")
    state["gates"]["specialist_review"] = "pass"
    add_decision(
        state,
        decision_id="D-01",
        topic="Ranh giới watermark",
        summary_vi="Chỉ ghi bảng watermark sau khi MERGE bảng đích thành công.",
        approved_by="user",
    )
    save_task(tdir, state)

    closeout = render_closeout(cfg, state, pending_proposals_count=2)
    assert "## Đã làm" in closeout
    assert "## Quyết định hiện hành" in closeout
    assert "D-01 (Ranh giới watermark)" in closeout
    assert "Có **2** bài học / `SKILL.md` mới" in closeout


def test_surgical_slicer_across_all_five_formats(tmp_path: Path) -> None:
    # 1. Jupyter / Fabric Notebook (.ipynb)
    nb = {
        "cells": [
            {"id": "c-init", "cell_type": "markdown", "source": ["# Setup Header\n"]},
            {
                "id": "c-merge",
                "cell_type": "code",
                "source": ["def apply_delta_merge(df):\n", "    return spark.sql('MERGE INTO tgt USING src')\n"],
            },
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    nb_path = tmp_path / "job.ipynb"
    nb_path.write_text(json.dumps(nb, indent=2), encoding="utf-8")
    assert "defs: apply_delta_merge" in render_toc(nb_path)
    assert "MERGE INTO tgt" in render_show(nb_path, "def:apply_delta_merge")
    assert "Setup Header" in render_show(nb_path, "cell:0")
    assert "MERGE INTO" in render_show(nb_path, "grep:MERGE")

    # 2. SQL (.sql)
    sql_path = tmp_path / "schema.sql"
    sql_path.write_text(
        "CREATE TABLE apps.orders (\n  order_id uuid PRIMARY KEY\n);\n\nCREATE INDEX idx_orders ON apps.orders(order_id);\n",
        encoding="utf-8",
    )
    assert "CREATE TABLE apps.orders" in render_toc(sql_path)
    assert "order_id uuid PRIMARY KEY" in render_show(sql_path, "CREATE TABLE apps.orders")

    # 3. Python (.py)
    py_path = tmp_path / "mod.py"
    py_path.write_text(
        "class OrderProcessor:\n    def process(self) -> int:\n        return 42\n",
        encoding="utf-8",
    )
    assert "class OrderProcessor" in render_toc(py_path)
    assert "return 42" in render_show(py_path, "OrderProcessor")

    # 4. Java (.java)
    java_path = tmp_path / "OrderController.java"
    java_path.write_text(
        "public class OrderController {\n"
        "    @GetMapping(\"/api/v1/orders\")\n"
        "    public String listOrders() {\n"
        "        return \"ok\";\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    toc_java = render_toc(java_path)
    assert "method listOrders" in toc_java
    assert "@GetMapping" in toc_java
    assert 'return "ok";' in render_show(java_path, "listOrders")

    # 5. Markdown (.md)
    md_path = tmp_path / "spec.md"
    md_path.write_text("# Spec\n\n## Contracts\nExact grain is `(entity_id)`.\n", encoding="utf-8")
    assert "## Contracts" in render_toc(md_path)
    assert "Exact grain" in render_show(md_path, "Contracts")
