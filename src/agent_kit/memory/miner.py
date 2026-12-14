from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent_kit.memory.store import MemoryStore

SEVERITY_LINE_RE = re.compile(
    r"(?:^|\*\*|\[|\|\s*)(P[0-3])\b[\]\*\s:|\-–—]*([^\n]{12,240})",
    re.MULTILINE,
)
DECISION_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(D-\d+|ADR-\d+|OD-\d+)(?:\*\*)?[\s:|\-–—]+([^\n]{10,220})",
    re.MULTILINE,
)
PATTERN_CLUSTERS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("missing_index_or_pk_order", "database", re.compile(r"\b(index|primary\s+key|composite\s+key|seq\s+scan|leading\s+column)\b", re.IGNORECASE)),
    ("merge_uniqueness_or_idempotency", "data_pipeline", re.compile(r"\b(merge|duplicate|dedup|idempoten|row_number|multi-match|watermark|replay)\b", re.IGNORECASE)),
    ("null_or_blank_semantics", "data_quality", re.compile(r"\b(null|blank|btrim|trim|coalesce|empty\s+string|whitespace|is_active)\b", re.IGNORECASE)),
    ("schema_or_ddl_drift", "schema", re.compile(r"\b(ddl|schema|column|alter\s+table|init_tables|drift|contract|nullable)\b", re.IGNORECASE)),
    ("lock_concurrency_or_retry", "orchestration", re.compile(r"\b(lock|concurren|timeout|retry|rollback|partial\s+failure|race|transaction)\b", re.IGNORECASE)),
    ("security_auth_or_config", "security", re.compile(r"\b(auth|token|secret|bearer|hardcode|gateway|injection|pii|sql\s+injection)\b", re.IGNORECASE)),
    ("api_contract_or_pagination", "api", re.compile(r"\b(dto|endpoint|pagination|page\s+size|openapi|status\s+code|envelope|fallback|label|code)\b", re.IGNORECASE)),
    ("encoding_or_platform_env", "tooling", re.compile(r"\b(utf-?8|cp1252|windows|encoding|timezone|timestamp|utc)\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class MiningReport:
    tasks_scanned: int
    reviews_scanned: int
    findings_extracted: int
    decisions_extracted: int
    lessons_recorded: int
    severity_counts: dict[str, int]
    cluster_counts: dict[str, int]
    top_findings: tuple[dict[str, Any], ...]


def _classify_cluster(text: str) -> tuple[str, str]:
    for pattern_key, domain, regex in PATTERN_CLUSTERS:
        if regex.search(text):
            return pattern_key, domain
    return "general_review_finding", "general"


def _extract_json_findings(path: Path) -> list[tuple[str, str, str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return []
    found: list[tuple[str, str, str]] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            sev_raw = str(obj.get("severity") or "").upper()
            if sev_raw in {"P0", "P1", "P2", "P3"}:
                title = str(
                    obj.get("title")
                    or obj.get("summary")
                    or obj.get("message")
                    or obj.get("description")
                    or ""
                ).strip()
                fix = str(
                    obj.get("recommendation")
                    or obj.get("fix")
                    or obj.get("resolution")
                    or obj.get("remediation")
                    or ""
                ).strip()
                if len(title) >= 10:
                    found.append((sev_raw, title[:220], fix[:200]))
            for val in obj.values():
                walk(val)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    return found


def _extract_md_findings(path: Path) -> list[tuple[str, str, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for match in SEVERITY_LINE_RE.finditer(text):
        sev = match.group(1).upper()
        summary = re.sub(r"\s+", " ", match.group(2)).strip(" |*`:-")
        if len(summary) < 16:
            continue
        lower = summary.lower()
        if any(noise in lower for noise in ("0 finding", "no p0", "no p1", "none found", "zero blocking", "blocking=0")):
            continue
        sig = f"{sev}:{lower[:60]}"
        if sig in seen:
            continue
        seen.add(sig)
        found.append((sev, summary[:220], ""))
    return found


def _extract_decisions(task_dir: Path) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    seen: set[str] = set()
    tfile = task_dir / "task.yaml"
    if tfile.is_file():
        try:
            tdata = yaml.safe_load(tfile.read_text(encoding="utf-8", errors="ignore")) or {}
            for dec in tdata.get("decisions", []) or []:
                if isinstance(dec, dict):
                    did = str(dec.get("id") or "D")
                    summary = str(dec.get("summary_vi") or dec.get("summary") or dec.get("topic") or "").strip()
                    if summary and did not in seen:
                        seen.add(did)
                        results.append((did, summary[:220]))
        except Exception:
            pass
    dfile = task_dir / "decision.md"
    if dfile.is_file():
        text = dfile.read_text(encoding="utf-8", errors="ignore")
        for match in DECISION_LINE_RE.finditer(text):
            did = match.group(1).upper()
            summary = re.sub(r"\s+", " ", match.group(2)).strip(" |*`:-")
            if summary and did not in seen:
                seen.add(did)
                results.append((did, summary[:220]))
    return results


def mine_task_history(
    store: MemoryStore,
    *,
    tasks_root: Path | None = None,
    record_to_store: bool = True,
    min_severities: tuple[str, ...] = ("P0", "P1", "P2"),
) -> MiningReport:
    root = (tasks_root or (store.repo_root / ".ai" / "tasks")).resolve()
    if not root.is_dir():
        return MiningReport(0, 0, 0, 0, 0, {}, {}, ())

    task_dirs = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_"))
    sev_counter: Counter[str] = Counter()
    cluster_counter: Counter[str] = Counter()
    reviews_scanned = 0
    findings_extracted = 0
    decisions_extracted = 0
    lessons_recorded = 0
    dedup_seen: set[str] = set()
    collected_top: list[dict[str, Any]] = []
    allowed = {s.upper() for s in min_severities}

    for tdir in task_dirs:
        task_id = tdir.name
        rev_dir = tdir / "reviews"
        task_findings: list[tuple[str, str, str]] = []
        if rev_dir.is_dir():
            for rfile in sorted(rev_dir.iterdir()):
                if not rfile.is_file():
                    continue
                if rfile.suffix == ".json":
                    reviews_scanned += 1
                    task_findings.extend(_extract_json_findings(rfile))
                elif rfile.suffix == ".md" and rfile.name.lower() != "readme.md":
                    reviews_scanned += 1
                    task_findings.extend(_extract_md_findings(rfile))

        for sev, summary, fix in task_findings:
            sev_counter[sev] += 1
            findings_extracted += 1
            pattern_key, domain = _classify_cluster(f"{summary} {fix}")
            cluster_counter[pattern_key] += 1
            if sev not in allowed:
                continue
            dedup_key = f"{task_id}:{sev}:{summary.lower()[:70]}"
            if dedup_key in dedup_seen:
                continue
            dedup_seen.add(dedup_key)
            if record_to_store:
                store.record_structured_lesson(
                    pattern_key=pattern_key,
                    domain=domain,
                    severity=sev,
                    symptom=summary,
                    root_cause=f"Detected in review of task {task_id}",
                    fix_pattern=fix or "Address review finding and lock via invariant/test",
                    source_task=task_id,
                )
                lessons_recorded += 1
            if sev in {"P0", "P1"} and len(collected_top) < 40:
                collected_top.append(
                    {
                        "task_id": task_id,
                        "severity": sev,
                        "pattern_key": pattern_key,
                        "domain": domain,
                        "summary": summary,
                    }
                )

        for did, dec_summary in _extract_decisions(tdir):
            decisions_extracted += 1
            if record_to_store:
                store.record_episode(
                    category="historical_decision",
                    title=f"{task_id} {did}",
                    content=dec_summary,
                    tags=["decision", task_id, did.lower()],
                )

    return MiningReport(
        tasks_scanned=len(task_dirs),
        reviews_scanned=reviews_scanned,
        findings_extracted=findings_extracted,
        decisions_extracted=decisions_extracted,
        lessons_recorded=lessons_recorded,
        severity_counts=dict(sorted(sev_counter.items())),
        cluster_counts=dict(cluster_counter.most_common()),
        top_findings=tuple(collected_top),
    )
