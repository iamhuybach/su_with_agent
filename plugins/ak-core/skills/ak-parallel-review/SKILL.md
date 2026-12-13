---
name: ak-parallel-review
description: >-
  Use this skill during the reviewing phase of Tier 1 or Tier 2 tasks to execute specialist reviewers
  concurrently via Antigravity's native run_workflow tool and record structured findings into task.yaml.
---

# Native Parallel Specialist Review

## Procedure
1. Generate the routed parallel workflow script for the task:
```powershell
python -m agent_kit route <task-id> --emit-workflow
```
   This writes `.ai/tasks/<task-id>/reviews/parallel_review_workflow.py` containing only the specialist reviewers matched to your diff and signals.

2. Execute the workflow concurrently using Antigravity's `run_workflow` tool:
   - Pass `ScriptPath` pointing to `.ai/tasks/<task-id>/reviews/parallel_review_workflow.py`.
   - Wait for completion and capture the printed JSON result payload.

3. Save the JSON payload to `.ai/tasks/<task-id>/reviews/specialist-result.json` and ingest it into `task.yaml`:
```powershell
python -m agent_kit gate ingest-review <task-id> --input .ai/tasks/<task-id>/reviews/specialist-result.json
```
4. If the task is **Tier 2** and all `P0`/`P1` findings are resolved, run the cross-model adversarial gate:
```powershell
python -m agent_kit gate risk <task-id>
```
