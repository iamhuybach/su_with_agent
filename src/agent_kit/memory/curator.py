"""Memory & Skill Synthesis Curator (`ak learn`).

Implements the gated Closed Learning Loop:
1. Extracts candidate user preferences, sharp-edge project rules, reviewer false-positive calibrations,
   and recurring multi-step procedural workflows from session observations and transcripts.
2. Stages proposals in `.ai/memory/proposals.yaml` (zero silent prompt poisoning!).
3. Synthesizes standard Antigravity on-demand `SKILL.md` bundles when a procedural pattern repeats
   `>= skill_synthesis_min_occurrences` times.
4. Applies approved proposals atomically with snapshot backup (`approve` / `reject` / `rollback`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

from agent_kit.memory.store import MemoryStore

# Multilingual cues indicating the operator is teaching a durable preference or correction
USER_CORRECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "user",
        re.compile(
            r"(?i)\b(luôn\s+luôn|từ\s+lần\s+sau|từ\s+giờ|đừng\s+bao\s+giờ|tôi\s+thích|tôi\s+muốn\s+bạn\s+luôn|"
            r"always\s+use|never\s+use|from\s+now\s+on|my\s+preference\s+is)\b"
        ),
    ),
    (
        "project",
        re.compile(
            r"(?i)\b(trong\s+dự\s+án\s+này|ở\s+repo\s+này|quy\s+tắc\s+của\s+repo|lưu\s+ý\s+khi\s+chạy|"
            r"in\s+this\s+repo|project\s+invariant|workaround\s+for)\b"
        ),
    ),
)


SKILL_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class LearningCurator:
    """Stages, synthesizes, approves, and rolls back learned memories and skills."""

    def __init__(
        self,
        store: MemoryStore,
        *,
        require_approval: bool = True,
        skill_synthesis_min_occurrences: int = 2,
    ) -> None:
        self.store = store
        self.require_approval = require_approval
        self.skill_min_occurrences = skill_synthesis_min_occurrences
        self.proposals_path = store.project_mem_dir / "proposals.yaml"
        self.proposals_dir = store.project_mem_dir / "proposals"
        self.observations_path = store.project_mem_dir / "observations.jsonl"
        self.staged_skills_dir = store.project_mem_dir / "staged_skills"

    def load_proposals(self) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        if self.proposals_path.is_file():
            loaded = yaml.safe_load(self.proposals_path.read_text(encoding="utf-8")) or []
            if isinstance(loaded, list):
                for item in loaded:
                    if isinstance(item, dict) and item.get("id"):
                        by_id[str(item["id"])] = item
        if self.proposals_dir.is_dir():
            for pfile in sorted(self.proposals_dir.glob("*.yaml")):
                try:
                    item = yaml.safe_load(pfile.read_text(encoding="utf-8"))
                except yaml.YAMLError:
                    continue
                if isinstance(item, dict) and item.get("id"):
                    by_id[str(item["id"])] = item
        return list(by_id.values())

    def save_proposals(self, proposals: list[dict[str, Any]]) -> None:
        self.store.project_mem_dir.mkdir(parents=True, exist_ok=True)
        self.proposals_dir.mkdir(parents=True, exist_ok=True)
        legacy_ids: set[str] = set()
        if self.proposals_path.is_file():
            loaded = yaml.safe_load(self.proposals_path.read_text(encoding="utf-8")) or []
            if isinstance(loaded, list):
                legacy_ids = {str(x.get("id")) for x in loaded if isinstance(x, dict) and x.get("id")}

        legacy_list: list[dict[str, Any]] = []
        for item in proposals:
            pid = str(item.get("id") or "")
            if not pid:
                continue
            if pid in legacy_ids and not (self.proposals_dir / f"{pid}.yaml").is_file():
                legacy_list.append(item)
            else:
                (self.proposals_dir / f"{pid}.yaml").write_text(
                    yaml.safe_dump(item, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
        if legacy_list or self.proposals_path.is_file():
            self.proposals_path.write_text(
                yaml.safe_dump(legacy_list, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )

    def pending_proposals(self) -> list[dict[str, Any]]:
        return [p for p in self.load_proposals() if p.get("status") == "pending"]

    def record_observation(self, event_type: str, payload: dict[str, Any]) -> None:
        self.store.project_mem_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
            "type": event_type,
            **payload,
        }
        with self.observations_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def stage_proposal(
        self,
        *,
        kind: str,  # "user_memory" | "project_memory" | "skill"
        title: str,
        content: str,
        trigger: str,
        skill_name: str = "",
        skill_markdown: str = "",
    ) -> dict[str, Any]:
        """Add a deduplicated learning proposal (or auto-apply if `require_approval=False` for memory)."""
        proposals = self.load_proposals()
        prop_id = "learn-" + hashlib.sha256(f"{kind}:{title}:{content}".encode("utf-8")).hexdigest()[:8]
        for existing in proposals:
            if existing.get("id") == prop_id:
                return existing

        entry: dict[str, Any] = {
            "id": prop_id,
            "kind": kind,
            "title": title,
            "content": content.strip(),
            "trigger": trigger,
            "status": "pending",
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        if kind == "skill" and skill_name and skill_markdown:
            if not SKILL_SLUG_RE.fullmatch(skill_name):
                raise ValueError(f"Invalid skill slug {skill_name!r}; expected lowercase kebab-case.")
            staged_file = (self.staged_skills_dir / skill_name / "SKILL.md").resolve()
            if not staged_file.is_relative_to(self.staged_skills_dir.resolve()):
                raise ValueError(f"Unsafe skill path rejected: {skill_name!r}")
            staged_file.parent.mkdir(parents=True, exist_ok=True)
            staged_file.write_text(skill_markdown, encoding="utf-8")
            entry["skill_name"] = skill_name
            entry["staged_path"] = staged_file.relative_to(self.store.repo_root).as_posix()

        proposals.append(entry)
        self.save_proposals(proposals)

        # Even if auto-learn is opted in for memory, skill synthesis ALWAYS requires human approval
        if not self.require_approval and kind in {"user_memory", "project_memory"}:
            self.approve(prop_id)
            return next(p for p in self.load_proposals() if p["id"] == prop_id)

        return entry

    def synthesize_skill_markdown(
        self,
        *,
        skill_name: str,
        description: str,
        steps: list[str],
        verification_cmd: str = "ak verify",
    ) -> str:
        """Generate a compliant, progressive-disclosure Antigravity `SKILL.md`."""
        slug = re.sub(r"[^a-z0-9-]+", "-", skill_name.lower()).strip("-")
        step_lines = "\n".join(f"{idx}. {step}" for idx, step in enumerate(steps, start=1))
        return (
            f"---\n"
            f"name: {slug}\n"
            f"description: >-\n"
            f"  {description.strip()}\n"
            f"---\n\n"
            f"# {slug}\n\n"
            f"Auto-synthesized procedural runbook from recurring verified workflows.\n\n"
            f"## Procedure\n\n"
            f"{step_lines}\n\n"
            f"## Verification\n\n"
            f"- Run `{verification_cmd}` and confirm exit status 0 before closing the step.\n"
        )

    def mine_session_signals(
        self,
        *,
        last_user_input: str = "",
        transcript_path: Path | None = None,
    ) -> list[dict[str, Any]]:
        """Inspect user message + session observations to stage high-signal learning proposals."""
        created: list[dict[str, Any]] = []

        # 1. Detect explicit operator preference / repo rule cues in user message
        cleaned_input = last_user_input.strip()
        if 12 <= len(cleaned_input) <= 500:
            for target_tier, pattern in USER_CORRECTION_PATTERNS:
                if pattern.search(cleaned_input):
                    kind = "user_memory" if target_tier == "user" else "project_memory"
                    concise = re.sub(r"\s+", " ", cleaned_input)[:200]
                    prop = self.stage_proposal(
                        kind=kind,
                        title=f"Operator guidance ({target_tier})",
                        content=concise,
                        trigger="user_input_cue",
                    )
                    if prop.get("status") == "pending":
                        created.append(prop)
                    break

        # 2. Mine observations.jsonl for recurring verify failures or recurring workflows
        if self.observations_path.is_file():
            pattern_counts: dict[str, list[dict[str, Any]]] = {}
            for line in self.observations_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    obs = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obs.get("type") == "verify_recovery":
                    sig = str(obs.get("signature", "generic-fix"))
                    pattern_counts.setdefault(sig, []).append(obs)
                elif obs.get("type") == "false_positive_finding":
                    summary = str(obs.get("summary", "")).strip()
                    if summary:
                        prop = self.stage_proposal(
                            kind="project_memory",
                            title=f"Reviewer calibration: {obs.get('reviewer', 'review')}",
                            content=f"False-positive calibration ({obs.get('finding_id', 'FP')}): {summary[:180]}",
                            trigger="rejected_false_positive",
                        )
                        created.append(prop)

            for sig, occurrences in pattern_counts.items():
                if len(occurrences) >= self.skill_min_occurrences:
                    slug = re.sub(r"[^a-z0-9-]+", "-", f"fix-{sig}".lower()).strip("-")[:40]
                    latest = occurrences[-1]
                    steps = latest.get("steps") or [
                        f"Diagnose recurring failure signature `{sig}`.",
                        f"Apply verified fix pattern: {latest.get('resolution', 'check encoding/config invariants')}.",
                    ]
                    md = self.synthesize_skill_markdown(
                        skill_name=slug,
                        description=f"Use when encountering recurring `{sig}` verification or runtime errors in this project.",
                        steps=steps,
                    )
                    prop = self.stage_proposal(
                        kind="skill",
                        title=f"Synthesize skill `{slug}` (observed {len(occurrences)}x)",
                        content=f"Recurring fix workflow for `{sig}`.",
                        trigger=f"recurring_pattern_{len(occurrences)}x",
                        skill_name=slug,
                        skill_markdown=md,
                    )
                    created.append(prop)

        # 3. Optional transcript scan for `/learn` or explicit correction turns
        if transcript_path is not None and transcript_path.is_file() and transcript_path.stat().st_size < 5_000_000:
            for line in transcript_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-30:]:
                if '"USER_INPUT"' in line or '"user"' in line:
                    for target_tier, pattern in USER_CORRECTION_PATTERNS:
                        if pattern.search(line):
                            # Extract text snippet conservatively
                            try:
                                obj = json.loads(line)
                                txt = str(obj.get("text") or obj.get("content") or "").strip()
                            except Exception:
                                txt = ""
                            if 15 <= len(txt) <= 300:
                                kind = "user_memory" if target_tier == "user" else "project_memory"
                                self.stage_proposal(
                                    kind=kind,
                                    title=f"Transcript preference ({target_tier})",
                                    content=re.sub(r"\s+", " ", txt)[:200],
                                    trigger="transcript_cue",
                                )

        return created

    def approve(self, proposal_id: str | None = None, *, approve_all: bool = False) -> list[str]:
        """Approve one or all pending learning proposals, updating memory/skills + episodic FTS5."""
        proposals = self.load_proposals()
        approved_ids: list[str] = []

        try:
            for item in proposals:
                if item.get("status") != "pending":
                    continue
                if not approve_all and item.get("id") != proposal_id:
                    continue

                kind = item.get("kind")
                if kind == "user_memory":
                    snap = self.store.append_bullet("user", item["content"])
                    item["snapshot_id"] = snap
                elif kind == "project_memory":
                    snap = self.store.append_bullet("project", item["content"])
                    item["snapshot_id"] = snap
                elif kind == "skill":
                    skill_name = str(item.get("skill_name", ""))
                    if not SKILL_SLUG_RE.fullmatch(skill_name):
                        raise ValueError(f"Invalid skill slug {skill_name!r}")
                    src_skill = (self.store.repo_root / str(item["staged_path"])).resolve()
                    if not src_skill.is_relative_to(self.staged_skills_dir.resolve()) or not src_skill.is_file():
                        raise FileNotFoundError(f"Valid staged skill file missing: {src_skill}")
                    skills_root = (self.store.repo_root / ".agents" / "skills").resolve()
                    dest_skill = (skills_root / skill_name / "SKILL.md").resolve()
                    if not dest_skill.is_relative_to(skills_root):
                        raise ValueError(f"Unsafe destination skill path: {dest_skill}")
                    dest_skill.parent.mkdir(parents=True, exist_ok=True)
                    dest_skill.write_text(src_skill.read_text(encoding="utf-8"), encoding="utf-8")
                    item["installed_skill_path"] = dest_skill.relative_to(self.store.repo_root).as_posix()

                self.store.record_episode(
                    category=str(kind),
                    title=str(item["title"]),
                    content=str(item["content"]),
                    tags=[str(item.get("trigger", "approved"))],
                )
                item["status"] = "approved"
                item["approved_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
                approved_ids.append(str(item["id"]))
        finally:
            if approved_ids:
                self.save_proposals(proposals)

        if not approved_ids and proposal_id:
            raise KeyError(f"Pending proposal {proposal_id!r} not found.")

        return approved_ids

    def reject(self, proposal_id: str) -> None:
        proposals = self.load_proposals()
        for item in proposals:
            if item.get("id") == proposal_id and item.get("status") == "pending":
                item["status"] = "rejected"
                item["rejected_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
                self.save_proposals(proposals)
                return
        raise KeyError(f"Pending proposal {proposal_id!r} not found.")

    def prune_expired_proposals(self, *, ttl_days: int = 14) -> list[str]:
        now = dt.datetime.now(dt.timezone.utc)
        cutoff = now - dt.timedelta(days=ttl_days)
        proposals = self.load_proposals()
        archived: list[str] = []
        for item in proposals:
            if item.get("status") != "pending":
                continue
            created_raw = str(item.get("created_at") or "").strip()
            if not created_raw:
                continue
            try:
                created_dt = dt.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if created_dt < cutoff:
                self.store.record_episode(
                    category="archived_proposal",
                    title=str(item.get("title") or item.get("id")),
                    content=str(item.get("content") or ""),
                    tags=["expired_proposal", str(item.get("kind", "memory"))],
                )
                item["status"] = "archived_ttl"
                item["archived_at"] = now.isoformat()
                archived.append(str(item["id"]))
        if archived:
            self.save_proposals(proposals)
        return archived

    def harvest_task_lessons(self, tdir: Path, state: dict[str, Any]) -> dict[str, Any]:
        from agent_kit.memory.miner import _classify_cluster

        task_id = str(state.get("task", {}).get("id") or tdir.name)
        scope_files = [str(f) for f in (state.get("scope", {}).get("files") or [])]
        pattern_counts: dict[str, int] = {}
        if self.store.lessons_path.is_file():
            for line in self.store.lessons_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                try:
                    pk = str(json.loads(line).get("pattern_key") or "")
                    if pk:
                        pattern_counts[pk] = pattern_counts.get(pk, 0) + 1
                except json.JSONDecodeError:
                    continue

        recorded = 0
        staged: list[str] = []
        for finding in state.get("findings", []) or []:
            sev = str(finding.get("severity") or "P2").upper()
            disp = str(finding.get("disposition") or "open")
            summary = str(finding.get("summary") or "").strip()
            note = str(finding.get("note") or "").strip()
            if not summary:
                continue
            if disp == "rejected-false-positive":
                self.record_observation(
                    "false_positive_finding",
                    {"finding_id": finding.get("id", "FP"), "reviewer": finding.get("source", "review"), "summary": f"{summary} ({note})"},
                )
                continue
            if sev not in {"P0", "P1", "P2"}:
                continue
            pattern_key, domain = _classify_cluster(f"{summary} {note}")
            new_count = pattern_counts.get(pattern_key, 0) + 1
            pattern_counts[pattern_key] = new_count
            self.store.record_structured_lesson(
                pattern_key=pattern_key,
                domain=domain,
                severity=sev,
                symptom=summary,
                root_cause=f"Task {task_id} ({finding.get('file') or 'scope'})",
                fix_pattern=note or "Resolved in task review cycle",
                files_glob=scope_files[:5],
                source_task=task_id,
                recurrence_count=new_count,
            )
            recorded += 1
            if sev in {"P0", "P1"} or new_count >= self.skill_min_occurrences:
                prop = self.stage_proposal(
                    kind="project_memory",
                    title=f"[{sev}][{pattern_key}] Guard from {task_id} ({new_count}x)",
                    content=f"{summary[:140]} -> {note[:100] or 'Enforce via Level 3 check/test'}",
                    trigger=f"task_harvest_{task_id}",
                )
                if prop.get("status") == "pending":
                    staged.append(str(prop["id"]))

        for dec in state.get("decisions", []) or []:
            did = str(dec.get("id") or "D")
            body = str(dec.get("decision") or dec.get("summary_vi") or "").strip()
            if body:
                self.store.record_episode(
                    category="task_decision",
                    title=f"{task_id} {did}: {dec.get('topic', '')}",
                    content=body,
                    tags=["decision", task_id],
                )

        return {"task_id": task_id, "lessons_recorded": recorded, "proposals_staged": staged}

    def compute_learning_metrics(self) -> dict[str, Any]:
        lessons: list[dict[str, Any]] = []
        if self.store.lessons_path.is_file():
            for line in self.store.lessons_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                try:
                    lessons.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        cluster_counts: dict[str, int] = {}
        p0_p1 = 0
        for item in lessons:
            pk = str(item.get("pattern_key") or "unknown")
            cluster_counts[pk] = cluster_counts.get(pk, 0) + 1
            if str(item.get("severity") or "").upper() in {"P0", "P1"}:
                p0_p1 += 1
        recurring = {k: v for k, v in cluster_counts.items() if v >= 2}
        proposals = self.load_proposals()
        scoped_count = len(list(self.store.scoped_dir.glob("*.md"))) if self.store.scoped_dir.is_dir() else 0
        active_guards = len(self.store.load_active_ephemeral_guards())
        return {
            "total_lessons": len(lessons),
            "p0_p1_lessons": p0_p1,
            "recurring_pattern_count": len(recurring),
            "top_clusters": dict(sorted(cluster_counts.items(), key=lambda kv: -kv[1])[:8]),
            "pending_proposals": sum(1 for p in proposals if p.get("status") == "pending"),
            "approved_proposals": sum(1 for p in proposals if p.get("status") == "approved"),
            "scoped_memory_files": scoped_count,
            "active_ephemeral_guards": active_guards,
        }
