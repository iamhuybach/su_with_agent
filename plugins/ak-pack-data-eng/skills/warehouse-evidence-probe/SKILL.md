---
name: warehouse-evidence-probe
description: >-
  Use this skill whenever data distribution, uniqueness, null rates, enum values, or live schemas are unknown
  on Microsoft Fabric SQL Analytics Endpoint or PostgreSQL, executing read-only probes with automatic offline fallback.
---

# Hybrid Warehouse Evidence Probe (`ak probe`)

Never guess live data distributions or column cardinality. Execute a bounded (`LIMIT 50`), PII-redacted read-only probe:

```powershell
# Microsoft Fabric Lakehouse SQL Analytics Endpoint (auto Entra ID or graceful fallback to .sql + .pyspark.py)
python -m agent_kit probe fabric_dev --id p01_key_uniqueness --task <task-id> --query "SELECT key_col, COUNT(*) AS cnt FROM dbo.target_table GROUP BY key_col HAVING COUNT(*) > 1"

# PostgreSQL Serving / Dev DB (100% automated read-only execution)
python -m agent_kit probe postgres_dev --id p02_null_audit --task <task-id> --query "SELECT COUNT(*) AS total, COUNT(label_col) AS non_null FROM apps.serving_table"
```

- If `status=EXECUTED`, read `.ai/tasks/<task-id>/evidence/results/<probe-id>.json`.
- If `status=FALLBACK_SCRIPT_GENERATED` (VPN/auth offline), present `.ai/tasks/<task-id>/evidence/probes/<probe-id>.fabric.sql` to the operator to run once.
