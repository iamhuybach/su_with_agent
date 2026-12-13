---
name: ak-memory-learn
description: >-
  Use this skill when the user teaches a preference, corrects agent behavior, asks to search past lessons,
  or wants to review, approve, reject, or roll back learned memory and auto-synthesized skills.
---

# Self-Learning Memory & Skill Curator (`ak memory` / `ak learn`)

## 1. Search Historical Episodes (Zero Idle Tokens)
Before debugging tricky environment, SQL, Spark, or JPA failures, query the SQLite FTS5 episodic vault:
```powershell
python -m agent_kit memory search "utf8 sqlfluff"
```

## 2. Stage a New Lesson or Reusable Skill
When the user states a preference or you solve a non-trivial project sharp edge:
```powershell
python -m agent_kit learn stage --kind user_memory --title "Concise rule" --content "Prefer X over Y..."
python -m agent_kit learn stage --kind project_memory --title "Env quirk" --content "Always pass -X utf8..."
```

## 3. Review, Approve, Reject, or Rollback
Memory mutations are gated to prevent prompt drift:
```powershell
python -m agent_kit learn list
python -m agent_kit learn approve <proposal-id>
python -m agent_kit learn approve --all
python -m agent_kit learn reject <proposal-id>
python -m agent_kit memory rollback
```
