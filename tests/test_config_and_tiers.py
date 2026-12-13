"""Tests for layered config loading, dynamic model aliases, and Adaptive 3-Tier classification."""

from __future__ import annotations

from pathlib import Path

import yaml

from agent_kit.config.loader import ConfigError, load_config
from agent_kit.engine.classifier import classify_change, match_glob
from tests._compat import raises


def test_dotdir_glob_matching_regression() -> None:
    assert match_glob(".ai/tasks/x.yaml", ".ai/**")
    assert not match_glob("ai/app.py", ".ai/**")
    assert not match_glob("git/service.py", ".git/**")
    assert match_glob(".env.production", "**/*.env*")


def test_dynamic_model_aliases_and_pack_overlays(tmp_path: Path) -> None:
    cfg_data = {
        "schema_version": 1,
        "project": {"id": "demo-platform", "name": "Demo Platform"},
        "packs": {"enabled": ["ak-core", "ak-pack-data-eng", "ak-pack-backend-jvm"]},
    }
    (tmp_path / "agent-kit.yaml").write_text(yaml.safe_dump(cfg_data), encoding="utf-8")

    cfg = load_config(tmp_path)
    tier1_arch = cfg.resolve_role_model("architect_tier1")
    tier2_arch = cfg.resolve_role_model("architect_tier2")
    risk_gate = cfg.resolve_role_model("adversarial_risk_gate")

    assert tier1_arch.model == "claude-opus-5-5"
    assert tier1_arch.transport == "claude_headless"
    assert tier2_arch.model == "claude-fable-5-2"
    assert tier2_arch.effort == "medium"
    assert risk_gate.model == "claude-fable-5-2"
    assert risk_gate.effort == "medium"

    # Domain packs merged specialist reviewers automatically
    reviewers = cfg.data["reviewers"]
    assert "spark-runtime-reviewer" in reviewers
    assert "sql-data-reviewer" in reviewers
    assert "api-contract-reviewer" in reviewers
    assert "jpa-performance-reviewer" in reviewers


def test_single_code_writer_invariant_enforced(tmp_path: Path) -> None:
    bad_cfg = {
        "schema_version": 1,
        "project": {"id": "bad", "name": "Bad"},
        "roles": {
            "second_writer": {
                "alias": "main_orchestrator",
                "writes": "code",
            }
        },
    }
    (tmp_path / "agent-kit.yaml").write_text(yaml.safe_dump(bad_cfg), encoding="utf-8")
    with raises(ConfigError, match="Single-writer invariant violated"):
        load_config(tmp_path)


def test_adaptive_three_tier_classification(tmp_path: Path) -> None:
    (tmp_path / "agent-kit.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "project": {"id": "demo", "name": "Demo"},
                "packs": {"enabled": ["ak-core", "ak-pack-data-eng", "ak-pack-backend-jvm"]},
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)

    # Tier 0: 1 file typo/doc/hotfix with no behavior change -> zero ceremony
    t0 = classify_change(cfg, files=["README.md"], signals=[], behavior_change=False)
    assert t0.tier == 0
    assert not t0.spec_required
    assert t0.routed_reviewers == ()

    # Tier 1: Backend controller + DTO + service change -> Opus Spec + Backend specialists
    t1 = classify_change(
        cfg,
        files=[
            "services/order/api/OrderController.java",
            "services/order/dto/OrderResponse.java",
            "services/order/service/OrderService.java",
        ],
        signals=["api_contract_change"],
    )
    assert t1.tier == 1
    assert t1.spec_required
    assert t1.architect_model is not None and t1.architect_model.model == "claude-opus-5-5"
    assert not t1.adversarial_gate_required
    rev_ids_t1 = {r.id for r in t1.routed_reviewers}
    assert "api-contract-reviewer" in rev_ids_t1
    assert "jpa-performance-reviewer" in rev_ids_t1

    # Tier 2: Data grain / MERGE notebook + PostgreSQL DDL -> Evidence + Fable Spec + Fable Adversarial Gate
    t2 = classify_change(
        cfg,
        files=["notebooks/transform_silver.ipynb", "sql/serving_ddl.sql"],
        signals=["data_model_change", "idempotency"],
    )
    assert t2.tier == 2
    assert t2.evidence_required
    assert t2.spec_required
    assert t2.architect_model is not None and t2.architect_model.model == "claude-fable-5-2"
    assert t2.adversarial_gate_required
    assert t2.adversarial_model is not None and t2.adversarial_model.model == "claude-fable-5-2"
    rev_ids_t2 = {r.id for r in t2.routed_reviewers}
    assert {"state-correctness-reviewer", "spark-runtime-reviewer", "sql-data-reviewer"}.issubset(
        rev_ids_t2
    )
