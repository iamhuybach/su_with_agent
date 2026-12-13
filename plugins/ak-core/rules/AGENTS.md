# Agent Kit Core Operating Constitution

## 1. Bilingual Discipline
- Keep all machine-read artifacts, code identifiers, specs, rules, skills, and structured YAML/JSON in **English** for peak cross-model reasoning fidelity.
- Deliver user conversations, turn closeouts (`ak closeout`), decision summaries, and operator runbooks in **Vietnamese** (unless `language.operator` is set to `en` in `agent-kit.yaml`).

## 2. Adaptive 3-Tier Workflow
Classify every change before editing code (`ak classify --files ...`):
- **Tier 0 (Nano / Hotfix)**: `<= 2` files, `low` risk, no contract/schema/behavior change -> Edit directly, run `ak verify`, no `.ai/tasks/` YAML ceremony.
- **Tier 1 (Standard)**: Create structured `task.yaml` (`ak task new`) -> Concise Contract Spec (`architect_standard` / Claude Opus when >=3 files or contract trade-offs) -> Implement -> `ak verify` -> Parallel Specialist Subagent Review (`run_workflow`).
- **Tier 2 (High/Critical Risk — grain, schema, CDC/watermark, cross-system, security)**: Read-only Evidence Probe (`ak probe`) -> Full Invariant & Failure-Mode Spec (`architect_complex` / Claude Fable) -> Implement -> `ak verify` -> Parallel Specialist Subagents -> Cross-Model Adversarial Risk Gate (`ak gate risk`) -> Runtime Runbook.

## 3. Token-Surgical Context Hygiene
- Never read files `> 20 KB` (especially `.ipynb`, large `.sql`, `.md`, controllers) end-to-end when inspecting structure. Run `ak toc <path>` and `ak show <path> <anchor>` first.
- Never pre-write full source files inside `spec.md` (`FILE:` / `END_FILE` blocks are prohibited). Specs define invariants, contracts, failure modes, and surgical edit anchors only.
- Query past episodes and bug-fix history on demand via `ak memory search "<query>"` rather than loading historical task folders.

## 4. Hard Safety Boundaries
- Never run `git push`, `git reset`, `git rebase`, `git commit --amend`, `git clean`, or recursive directory deletes. Commit only when the user's current turn explicitly requests a commit.
- Never fabricate unknown runtime data distributions, schemas, or null rates; execute or generate a read-only `ak probe` instead.
- Never mark any verification or review gate `pass` while a `P0` or `P1` finding is unresolved or when verification ran in `--diagnostic` mode.
