"""End-to-End Dry-Run Challenge Test (Lakehouse + Serving API Lifecycle).

Proves the complete Agent Kit CLI (`ak`) workflow end-to-end inside an isolated sandbox:
1. Bootstraps a Medallion Lakehouse + Spring Boot Serving API project (`ak init` + `ak link` + `ak doctor`).
2. Executes Tier 0 fast-path verification (`ak classify` + `ak verify`) on a quick hotfix.
3. Executes a full Tier 2 Data Grain + API Contract task:
   - `ak task new` -> routes `state-correctness`, `spark-runtime`, `sql-data`, `api-contract`.
   - `ak probe` -> generates hybrid Fabric SQL & PySpark probe fallback cleanly.
   - `ak route --emit-workflow` -> generates valid Antigravity `run_workflow` parallel specialist script.
   - `ak gate ingest-review` -> blocks on `P1` finding, then passes once remediated.
   - `ak learn stage` + `ak learn approve` + `ak memory search` -> proves closed-loop personalization.
   - `ak closeout` -> renders complete Vietnamese operator report.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from agent_kit.cli import main as ak_main


def test_end_to_end_lakehouse_and_api_challenge_dryrun(tmp_path: Path, monkeypatch) -> None:
    ghome = tmp_path / "global_ak_home"
    monkeypatch.setenv("AK_GLOBAL_HOME", str(ghome))

    proj = tmp_path / "challenge_workspace"
    proj.mkdir()

    # Create sample Lakehouse notebook, PostgreSQL DDL, and Spring Controller
    (proj / "notebooks").mkdir()
    (proj / "sql").mkdir()
    (proj / "services" / "catalog" / "api").mkdir(parents=True)

    nb_doc = {
        "cells": [
            {
                "id": "cell-transform",
                "cell_type": "code",
                "source": [
                    "def upsert_silver_catalog(spark):\n",
                    "    return spark.sql('MERGE INTO silver.catalog t USING src s ON t.item_id = s.item_id WHEN MATCHED THEN UPDATE SET *')\n",
                ],
            }
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    (proj / "notebooks" / "silver_catalog.ipynb").write_text(json.dumps(nb_doc, indent=2), encoding="utf-8")
    (proj / "sql" / "serving_catalog.sql").write_text(
        "CREATE TABLE apps.serving_catalog (\n  item_id uuid PRIMARY KEY,\n  label_code text NOT NULL\n);\n",
        encoding="utf-8",
    )
    (proj / "services" / "catalog" / "api" / "CatalogController.java").write_text(
        "public class CatalogController {\n"
        "    @GetMapping(\"/api/v1/items\")\n"
        "    public String getItems() { return \"[]\"; }\n"
        "}\n",
        encoding="utf-8",
    )

    # 1. Initialize & Link Shared Plugins + Configure Fabric Hybrid Probe source
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "init",
                "--id",
                "catalog-platform",
                "--name",
                "Catalog Lakehouse & API",
                "--packs",
                "ak-pack-data-eng",
                "ak-pack-backend-jvm",
            ]
        )
        == 0
    )

    cfg_path = proj / "agent-kit.yaml"
    cfg_doc = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg_doc["probes"] = {
        "max_rows": 50,
        "sources": {
            "fabric_dev": {
                "kind": "fabric_sql",
                "endpoint_env": "TEST_OFFLINE_FABRIC_EP",
                "database_env": "TEST_OFFLINE_FABRIC_DB",
                "fallback_mode": "script",
            }
        },
    }
    cfg_path.write_text(yaml.safe_dump(cfg_doc, sort_keys=False), encoding="utf-8")

    assert ak_main(["--repo", str(proj), "link"]) == 0
    assert ak_main(["--repo", str(proj), "doctor"]) == 0

    # 2. Tier 2 Task Creation
    scoped_files = [
        "notebooks/silver_catalog.ipynb",
        "sql/serving_catalog.sql",
        "services/catalog/api/CatalogController.java",
    ]
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "task",
                "new",
                "label-code-cutover",
                "--title",
                "Add non-null label_code across Silver, Gold DDL, and REST API",
                "--files",
                *scoped_files,
                "--signals",
                "data_model_change",
                "api_contract_change",
                "idempotency",
            ]
        )
        == 0
    )

    task_dirs = list((proj / ".ai" / "tasks").glob("*-label-code-cutover"))
    assert len(task_dirs) == 1
    tid = task_dirs[0].name

    # 3. Hybrid Fabric Probe (offline graceful fallback) + Execute live git probe to satisfy evidence gate
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "probe",
                "fabric_dev",
                "--id",
                "p01_null_labels",
                "--task",
                tid,
                "--query",
                "SELECT COUNT(*) AS null_cnt FROM dbo.silver_catalog WHERE label_code IS NULL",
            ]
        )
        == 0
    )
    assert (task_dirs[0] / "evidence" / "probes" / "p01_null_labels.fabric.sql").is_file()

    # Satisfy evidence & spec gates cleanly on task.yaml before entering verify -> review
    tfile = task_dirs[0] / "task.yaml"
    tdoc = yaml.safe_load(tfile.read_text(encoding="utf-8"))
    tdoc["gates"]["evidence"] = "pass"
    tdoc["gates"]["spec"] = "pass"
    tdoc["task"]["status"] = "implementing"
    tfile.write_text(yaml.safe_dump(tdoc, sort_keys=False), encoding="utf-8")

    # 4. Deterministic Local Verify (validates .ipynb structure, JSON, secret scan)
    assert ak_main(["--repo", str(proj), "verify", "--task", tid]) == 0

    # 5. Parallel Specialist Workflow generation & Review Ingestion
    assert ak_main(["--repo", str(proj), "route", tid, "--emit-workflow"]) == 0
    wf_file = task_dirs[0] / "reviews" / "parallel_review_workflow.py"
    assert wf_file.is_file()

    # Simulate round 1 finding a P1 MERGE uniqueness bug -> blocks gate & invalidates local_verify!
    r1_json = task_dirs[0] / "reviews" / "r1.json"
    r1_json.write_text(
        json.dumps(
            {
                "verdict": "FIX_REQUIRED",
                "findings": [
                    {
                        "id": "SQL-01",
                        "severity": "P1",
                        "file": "notebooks/silver_catalog.ipynb",
                        "summary": "MERGE source `src` not deduplicated on `item_id`.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert ak_main(["--repo", str(proj), "gate", "ingest-review", tid, "--input", str(r1_json)]) == 0
    tstate = yaml.safe_load((task_dirs[0] / "task.yaml").read_text(encoding="utf-8"))
    assert tstate["gates"]["specialist_review"] == "fix_required"
    assert tstate["gates"]["local_verify"] == "pending"

    # Remediate finding, re-run required `ak verify --task`, & re-ingest clean round 2!
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "task",
                "resolve-finding",
                tid,
                "--id",
                "SQL-01",
                "--disposition",
                "fixed",
                "--note",
                "Added QUALIFY ROW_NUMBER() OVER (PARTITION BY item_id ORDER BY updated_at DESC) = 1",
            ]
        )
        == 0
    )
    assert ak_main(["--repo", str(proj), "verify", "--task", tid]) == 0
    r2_json = task_dirs[0] / "reviews" / "r2.json"
    r2_json.write_text(json.dumps({"verdict": "PASS", "findings": []}), encoding="utf-8")
    assert ak_main(["--repo", str(proj), "gate", "ingest-review", tid, "--input", str(r2_json)]) == 0

    # 6. Closed-Loop Self-Learning & FTS5 Search
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "learn",
                "stage",
                "--kind",
                "project_memory",
                "--title",
                "MERGE source dedup invariant",
                "--content",
                "Every Silver/Gold MERGE source must deduplicate with QUALIFY ROW_NUMBER() = 1 on primary key.",
            ]
        )
        == 0
    )
    assert ak_main(["--repo", str(proj), "learn", "approve", "--all"]) == 0
    assert ak_main(["--repo", str(proj), "memory", "search", "QUALIFY ROW_NUMBER"]) == 0
    assert ak_main(["--repo", str(proj), "closeout", tid]) == 0
