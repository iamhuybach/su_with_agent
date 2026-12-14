# Agent Kit (`ak`) — Adaptive Multi-Project AI Engineering Harness

A zero-bloat, self-learning AI engineering harness built natively for **Google Antigravity** (with cross-model headless gates on **Claude Code Opus / Fable**), tailored for **Data Engineering** (PySpark, Spark SQL, Delta Lake, Microsoft Fabric, Databricks, `.ipynb`) and **Backend Development** (Java, Spring Boot, JPA, PostgreSQL, REST/OpenAPI, Testcontainers).

---

## Why This Architecture? (5 Core Principles)

1. **Adaptive 3-Tier Ceremony (`ak classify`)**:
   - **Tier 0 (Nano / Hotfix, `<= 2` files, low risk)**: Zero `.ai/tasks/` YAML paperwork — guarded by `PreToolUse` safety firewall + deterministic `ak verify`.
   - **Tier 1 (Standard Feature / Bugfix)**: Structured `task.yaml` + **Claude Opus** (`architect_standard`) concise Contract Spec + **Parallel Specialist Subagents** (`run_workflow` on Gemini `pro`/`flash`).
   - **Tier 2 (High/Critical — grain changes, CDC/MERGE watermarks, cross-system contracts)**: Hybrid Read-Only Evidence Probe (`ak probe`) + **Claude Fable** (`architect_complex`) Invariant & Failure-Mode Spec + Implementation + `ak verify` + Parallel Specialist Subagents + **Cross-Model Adversarial Risk Gate** (`ak gate risk` via Claude Fable challenging Gemini-authored code).
2. **Composable Native Plugins & High Token ROI**:
   - Packaged as modular Antigravity Plugins (`ak-core`, `ak-pack-data-eng`, `ak-pack-backend-jvm`).
   - **Progressive Disclosure**: On-demand `SKILL.md` runbooks cost **0 tokens** until activated; heavy file slicing (`ak toc` / `ak show` for `.ipynb`, `.sql`, `.py`, `.java`, `.md`) runs via CLI rather than bloating every turn with 20+ MCP tool schemas; read-only Postgres MCP activates strictly when opted in.
3. **Structured YAML State + Bilingual Operator Experience**:
   - All machine-read specs, schemas, rules, and skills remain in crisp **English** for maximum Gemini + Claude reasoning accuracy.
   - Operator closeouts (`ak closeout`), decision ledgers, and learning reviews render automatically in **Vietnamese**.
   - Retires fragile Markdown heading regex-scraping and `FILE:`/`END_FILE` `materialize` code-dump blocks.
4. **Closed-Loop Self-Learning Harness (Hermes-Inspired, Native Lifecycle Hooks)**:
   - Runs natively inside Antigravity's `SessionStart`, `PreToolUse`, `PostToolUse`, and `Stop` hooks (zero external wrapper double-token tax!).
   - **3-Tier Memory**: Global Operator Profile (`~/.agent-kit/USER.md` `<= 1,500` chars) + Project Semantic Memory (`.ai/memory/PROJECT_MEMORY.md` `<= 2,500` chars) + zero-idle-token SQLite FTS5 Episodic Vault (`~/.agent-kit/episodes.db`, searchable via `ak memory search`).
   - **Autonomous `SKILL.md` Synthesis + Human Approval / Rollback Gate**: Stages learned preferences, reviewer false-positive calibrations, and recurring fix runbooks in `.ai/memory/proposals.yaml` (`ak learn list`, `ak learn approve`, `ak memory rollback`).
5. **Dual Multi-Project Distribution (`ak link` & `ak vendor`)**:
   - **Shared Plugins (`ak link`, default)**: Target project repos commit only `agent-kit.yaml`, `.agents/plugins.json`, `AGENTS.md`, and `.ai/memory/PROJECT_MEMORY.md`. Upgrade once, apply everywhere.
   - **Self-Contained Team Export (`ak vendor`)**: Vendors enabled plugins + pure-Python runtime + `lock.json` SHA-256 checksum manifest (with no-clobber protection and `--dry-run`) when sharing a repository with teammates.

---

## Quickstart

### 1. Install `agent-kit` & Sync Global Plugins (Once per Machine)

```powershell
python -m pip install -e ".[dev]"
ak install-global
```

`ak install-global` copies the 4 shipped plugins (`ak-core`, `ak-mission-control`, `ak-pack-data-eng`, `ak-pack-backend-jvm`) into `~/.gemini/config/plugins/`.

### 2. Adopt in Any Project (Portable Shared Plugins Mode — Recommended)

```powershell
ak --repo "D:\Path\To\YourProject" init --id my-data-platform --name "My Data Platform" --packs ak-pack-data-eng ak-pack-backend-jvm
ak --repo "D:\Path\To\YourProject" link
ak --repo "D:\Path\To\YourProject" doctor
```

By default, `ak link` writes `"path": "~/.gemini/config/plugins"` in `.agents/plugins.json` and uses relative paths (e.g. `.agents/postgres-mcp-overrides.txt`) in `.agents/mcp_config.json`. No machine-specific drive paths (`C:/`, `D:/`) are committed to Git.

- **Using the same repo on another machine**: clone `su_with_agent`, run `python -m pip install -e .` + `ak install-global`, then clone your project repo and run `ak doctor` — zero edits to `.agents/plugins.json` or `.agents/mcp_config.json` needed.
- **Developing plugins locally**: pass `ak link --local-source --force` if you want `.agents/plugins.json` to point directly at your local `su_with_agent/plugins/` checkout (do not commit the machine-specific path).
- **Teammates without `su_with_agent`**: run `ak --repo "D:\Path\To\YourProject" vendor` anytime to export a self-contained bundle into the project repo.

### 3. Daily Commands (`ak`)

```powershell
# 1. Classify tier & preview routed specialist reviewers
ak classify --files notebooks/transform.ipynb sql/serve.sql --signals data_model_change idempotency

# 2. Slice large notebooks, SQL, Python, Java, or Markdown (>20KB) with zero context waste
ak toc notebooks/transform.ipynb
ak show notebooks/transform.ipynb cell:2-4

# 3. Create Tier 1 / Tier 2 task & run hybrid read-only evidence probe
ak task new align-serving-contract --title "Align serving table grain and DTO" --files notebooks/transform.ipynb sql/serve.sql --signals data_model_change
ak probe fabric_dev --id p01_grain --task 20261214-align-serving-contract --query "SELECT key_col, COUNT(*) FROM dbo.entity GROUP BY key_col HAVING COUNT(*) > 1"

# 4. Run Spec Gate (Opus for Tier 1, Fable for Tier 2), Local Verify, Parallel Review & Adversarial Gate
ak gate spec 20261214-align-serving-contract
ak verify --task 20261214-align-serving-contract
ak route 20261214-align-serving-contract --emit-workflow
ak gate risk 20261214-align-serving-contract

# 5. Inspect & approve self-learning memory / synthesized skills, then render Vietnamese closeout
ak learn list
ak learn approve --all
ak closeout 20261214-align-serving-contract
```
