---
name: ak-workflow
description: >-
  Use this skill to classify changes into Tier 0/1/2, manage structured task.yaml lifecycles,
  invoke Claude Opus/Fable spec & adversarial risk gates, and render Vietnamese operator closeouts.
---

# Agent Kit Adaptive 3-Tier Workflow (`ak`)

## 1. Classify Before Coding
Run classification on target files and risk signals:
```powershell
python -m agent_kit classify --files path/to/file1.py path/to/file2.sql --signals idempotency
```
- **Tier 0**: Implement directly, then run `python -m agent_kit verify`.
- **Tier 1 / Tier 2**: Create a structured task:
```powershell
python -m agent_kit task new <slug> --title "Short English title" --files path/to/file1.py --signals idempotency
```

## 2. Context, Gates & Verification
- Inspect compact task state: `python -m agent_kit context <task-id>`
- Run read-only evidence probes (Tier 2): `python -m agent_kit probe <source> --id p01 --query "SELECT ..." --task <task-id>`
- Run headless Spec Gate (Opus for Tier 1, Fable for Tier 2): `python -m agent_kit gate spec <task-id>`
- Run deterministic local verification: `python -m agent_kit verify --task <task-id>`
- Generate native parallel review workflow script: `python -m agent_kit route <task-id> --emit-workflow`
- Run Tier 2 Cross-Model Adversarial Risk Gate (Claude Fable): `python -m agent_kit gate risk <task-id>`

## 3. Turn Closeout
Render the Vietnamese operator summary from `task.yaml`:
```powershell
python -m agent_kit closeout <task-id>
```
