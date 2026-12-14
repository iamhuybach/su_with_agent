"""3-Tier Token-Bounded Memory Store (Hermes-inspired, built natively for Antigravity).

Tiers:
1. Global Operator Profile (`~/.agent-kit/USER.md`, bounded <= `user_max_chars`, default 1,500 chars):
   Personal preferences, communication rules, coding taste across all projects.
2. Project Semantic Memory (`<repo>/.ai/memory/PROJECT_MEMORY.md`, bounded <= `project_max_chars`, default 2,500 chars):
   Durable project facts, verified environment quirks, data/API gotchas, reviewer false-positive calibrations.
3. Episodic FTS5 Vault (`~/.agent-kit/episodes.db` SQLite FTS5 + `<repo>/.ai/memory/ledger.jsonl`):
   Zero startup token cost! Indexes historical bug fixes, user corrections, and task trajectories for on-demand `ak memory search`.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent_kit.engine.classifier import matches_any_glob


class MemoryBudgetError(ValueError):
    """Raised when a memory write exceeds the strict character budget."""


@dataclass(frozen=True)
class EpisodeHit:
    episode_id: str
    project_id: str
    category: str
    title: str
    content: str
    created_at: str


DEFAULT_USER_HEADER = (
    "# Operator Profile (USER.md)\n"
    "<!-- Strictly bounded personal preferences loaded at SessionStart -->\n"
)

DEFAULT_PROJECT_HEADER = (
    "# Project Semantic Memory (PROJECT_MEMORY.md)\n"
    "<!-- Strictly bounded durable facts & sharp edges loaded at SessionStart -->\n"
)


def global_memory_home(custom_home: Path | None = None) -> Path:
    if custom_home is not None:
        return custom_home.resolve()
    env_home = os.environ.get("AK_GLOBAL_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".agent-kit").resolve()


class MemoryStore:
    """Manages bounded Markdown memory files, atomic snapshots/rollbacks, and SQLite FTS5 episodic search."""

    def __init__(
        self,
        repo_root: Path,
        *,
        project_id: str = "default",
        global_home: Path | None = None,
        user_max_chars: int = 1500,
        project_max_chars: int = 2500,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.project_id = project_id
        self.global_home = global_memory_home(global_home)
        self.user_max_chars = user_max_chars
        self.project_max_chars = project_max_chars

        self.user_md_path = self.global_home / "USER.md"
        self.episodes_db_path = self.global_home / "episodes.db"

        self.project_mem_dir = self.repo_root / ".ai" / "memory"
        self.project_md_path = self.project_mem_dir / "PROJECT_MEMORY.md"
        self.snapshots_dir = self.project_mem_dir / "snapshots"
        self.ledger_path = self.project_mem_dir / "ledger.jsonl"
        self.lessons_path = self.project_mem_dir / "lessons.jsonl"
        self.ephemeral_guards_path = self.project_mem_dir / "ephemeral_guards.yaml"
        self.scoped_dir = self.project_mem_dir / "scoped"

    def _activate_sandbox_fallback_home(self) -> None:
        fallback = self.repo_root / ".ai" / "memory" / "operator_local"
        fallback.mkdir(parents=True, exist_ok=True)
        self.global_home = fallback
        self.user_md_path = self.global_home / "USER.md"
        self.episodes_db_path = self.global_home / "episodes.db"

    def _atomic_write_text(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_str = tempfile.mkstemp(prefix=".ak-tmp-", dir=str(path.parent))
        tmp_path = Path(tmp_str)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.replace(tmp_path, path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def _connect_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.episodes_db_path, timeout=15.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def ensure_initialized(self) -> None:
        self.project_mem_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.global_home.mkdir(parents=True, exist_ok=True)
            if not self.user_md_path.is_file():
                self._atomic_write_text(self.user_md_path, DEFAULT_USER_HEADER)
        except OSError:
            self._activate_sandbox_fallback_home()
            if not self.user_md_path.is_file():
                self._atomic_write_text(self.user_md_path, DEFAULT_USER_HEADER)

        if not self.project_md_path.is_file():
            self._atomic_write_text(self.project_md_path, DEFAULT_PROJECT_HEADER)
        self._init_fts_db()
        self.sync_project_jsonl_to_fts()

    def _init_fts_db(self) -> None:
        for attempt in range(2):
            try:
                self.global_home.mkdir(parents=True, exist_ok=True)
                with contextlib.closing(self._connect_db()) as conn, conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS episodes (
                            episode_id TEXT PRIMARY KEY,
                            project_id TEXT NOT NULL,
                            category TEXT NOT NULL,
                            title TEXT NOT NULL,
                            content TEXT NOT NULL,
                            tags TEXT NOT NULL,
                            created_at TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                            episode_id UNINDEXED,
                            project_id,
                            category,
                            title,
                            content,
                            tags
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sync_state (
                            source_key TEXT PRIMARY KEY,
                            size_bytes INTEGER NOT NULL,
                            mtime_ns INTEGER NOT NULL
                        )
                        """
                    )
                return
            except (OSError, sqlite3.OperationalError):
                if attempt == 0:
                    self._activate_sandbox_fallback_home()
                else:
                    raise

    def read_user_memory(self) -> str:
        if not self.user_md_path.is_file():
            return ""
        return self.user_md_path.read_text(encoding="utf-8")[: self.user_max_chars]

    def read_project_memory(self) -> str:
        if not self.project_md_path.is_file():
            return ""
        return self.project_md_path.read_text(encoding="utf-8")[: self.project_max_chars]

    def create_snapshot(self, label: str = "pre-update", scope: str = "both") -> str:
        """Create a restorable microsecond-ordered snapshot of scoped memory files before mutation."""
        self.ensure_initialized()
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        raw_u = self.user_md_path.read_bytes() if self.user_md_path.is_file() else b""
        raw_p = self.project_md_path.read_bytes() if self.project_md_path.is_file() else b""
        digest = hashlib.sha256(raw_u + b"|" + raw_p).hexdigest()[:8]
        snap_id = f"{ts}-{label}-{digest}"
        snap_folder = self.snapshots_dir / snap_id
        snap_folder.mkdir(parents=True, exist_ok=True)
        if scope in {"user", "both"} and self.user_md_path.is_file():
            shutil.copy2(self.user_md_path, snap_folder / "USER.md")
        if scope in {"project", "both"} and self.project_md_path.is_file():
            shutil.copy2(self.project_md_path, snap_folder / "PROJECT_MEMORY.md")
        return snap_id

    def list_snapshots(self) -> list[str]:
        if not self.snapshots_dir.is_dir():
            return []
        return sorted((p.name for p in self.snapshots_dir.iterdir() if p.is_dir()), reverse=True)

    def rollback(self, snapshot_id: str | None = None) -> str:
        """Restore memory file(s) captured in the latest (or named) snapshot."""
        snaps = self.list_snapshots()
        if not snaps:
            raise FileNotFoundError("No memory snapshots exist to rollback to.")
        target = snapshot_id or snaps[0]
        if Path(target).name != target or ".." in Path(target).parts:
            raise ValueError(f"Unsafe snapshot identifier rejected: {target!r}")
        snap_folder = (self.snapshots_dir / target).resolve()
        if not snap_folder.is_relative_to(self.snapshots_dir.resolve()) or not snap_folder.is_dir():
            raise FileNotFoundError(f"Snapshot {target!r} not found.")
        if (snap_folder / "USER.md").is_file():
            self._atomic_write_text(self.user_md_path, (snap_folder / "USER.md").read_text(encoding="utf-8"))
        if (snap_folder / "PROJECT_MEMORY.md").is_file():
            self._atomic_write_text(
                self.project_md_path, (snap_folder / "PROJECT_MEMORY.md").read_text(encoding="utf-8")
            )
        return target

    def append_bullet(self, target: str, bullet_line: str) -> str:
        """Safely append a deduplicated bullet into `user` or `project` memory within strict character bounds."""
        self.ensure_initialized()
        clean_bullet = "- " + bullet_line.strip().lstrip("-* ").strip()
        if target == "user":
            path = self.user_md_path
            limit = self.user_max_chars
            header = DEFAULT_USER_HEADER
        elif target == "project":
            path = self.project_md_path
            limit = self.project_max_chars
            header = DEFAULT_PROJECT_HEADER
        else:
            raise ValueError(f"Invalid memory target {target!r} (expected 'user' or 'project').")

        current = path.read_text(encoding="utf-8") if path.is_file() else header
        if clean_bullet.casefold() in current.casefold():
            return "already_present"

        candidate = current.rstrip() + "\n" + clean_bullet + "\n"
        if len(candidate) > limit:
            raise MemoryBudgetError(
                f"Cannot write to {path.name}: {len(candidate)} chars exceeds hard cap {limit} chars. "
                "Compact old entries or store detail in episodic FTS5 instead."
            )

        snap_id = self.create_snapshot(label=f"update-{target}", scope=target)
        self._atomic_write_text(path, candidate)
        return snap_id

    def record_episode(
        self,
        *,
        category: str,
        title: str,
        content: str,
        tags: list[str] | None = None,
    ) -> str:
        """Record an episode in both SQLite FTS5 (`episodes.db`) and local project `ledger.jsonl`."""
        self.ensure_initialized()
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        raw_key = f"{self.project_id}:{category}:{title}:{content}"
        ep_id = "ep-" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
        tag_str = ",".join(tags or [])

        with contextlib.closing(self._connect_db()) as conn, conn:
            existing = conn.execute(
                "SELECT 1 FROM episodes WHERE episode_id = ?", (ep_id,)
            ).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO episodes (episode_id, project_id, category, title, content, tags, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (ep_id, self.project_id, category, title, content, tag_str, now),
                )
                conn.execute(
                    "INSERT INTO episodes_fts (episode_id, project_id, category, title, content, tags) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (ep_id, self.project_id, category, title, content, tag_str),
                )

        ledger_entry: dict[str, Any] = {
            "episode_id": ep_id,
            "project_id": self.project_id,
            "category": category,
            "title": title,
            "content": content,
            "tags": tags or [],
            "created_at": now,
        }
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ledger_entry, ensure_ascii=False) + "\n")
        return ep_id

    def record_structured_lesson(
        self,
        *,
        pattern_key: str,
        domain: str,
        severity: str,
        symptom: str,
        root_cause: str,
        fix_pattern: str,
        files_glob: list[str] | None = None,
        source_task: str = "",
        recurrence_count: int = 1,
    ) -> str:
        self.ensure_initialized()
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        raw_key = f"{self.project_id}:lesson:{pattern_key}:{source_task}:{symptom[:80]}"
        lesson_id = "les-" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
        entry: dict[str, Any] = {
            "lesson_id": lesson_id,
            "project_id": self.project_id,
            "pattern_key": pattern_key,
            "domain": domain,
            "severity": severity.upper(),
            "symptom": symptom.strip(),
            "root_cause": root_cause.strip(),
            "fix_pattern": fix_pattern.strip(),
            "files_glob": list(files_glob or []),
            "source_task": source_task,
            "recurrence_count": int(recurrence_count),
            "created_at": now,
        }
        existing_ids: set[str] = set()
        if self.lessons_path.is_file():
            for line in self.lessons_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if not line.strip():
                    continue
                try:
                    existing_ids.add(str(json.loads(line).get("lesson_id", "")))
                except json.JSONDecodeError:
                    continue
        if lesson_id not in existing_ids:
            with self.lessons_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        content = f"[{severity.upper()}][{domain}] {symptom.strip()} -> Fix: {fix_pattern.strip()}"
        if root_cause.strip():
            content += f" (Cause: {root_cause.strip()})"
        self.record_episode(
            category="structured_lesson",
            title=f"{pattern_key} ({source_task or domain})",
            content=content,
            tags=[domain, severity.lower(), pattern_key],
        )
        return lesson_id

    def load_active_ephemeral_guards(
        self,
        *,
        today: dt.date | None = None,
        done_task_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not self.ephemeral_guards_path.is_file():
            return []
        try:
            loaded = yaml.safe_load(self.ephemeral_guards_path.read_text(encoding="utf-8")) or []
        except yaml.YAMLError:
            return []
        if not isinstance(loaded, list):
            return []
        ref_day = today or dt.date.today()
        done_set = set(done_task_ids or set())
        tasks_dir = self.repo_root / ".ai" / "tasks"
        active: list[dict[str, Any]] = []
        for item in loaded:
            if not isinstance(item, dict):
                continue
            exp_raw = str(item.get("expires_on") or "").strip()
            if exp_raw:
                try:
                    if dt.date.fromisoformat(exp_raw) < ref_day:
                        continue
                except ValueError:
                    pass
            dep_task = str(item.get("expires_when_task_done") or "").strip()
            if dep_task:
                if dep_task in done_set:
                    continue
                tfile = tasks_dir / dep_task / "task.yaml"
                if tfile.is_file():
                    try:
                        tdata = yaml.safe_load(tfile.read_text(encoding="utf-8")) or {}
                        if tdata.get("task", {}).get("status") == "done":
                            continue
                    except Exception:
                        pass
            active.append(item)
        return active

    def match_scoped_memories(
        self,
        files: list[str],
        *,
        max_chars_per_scope: int = 1500,
    ) -> list[tuple[str, str]]:
        if not self.scoped_dir.is_dir() or not files:
            return []
        matched: list[tuple[str, str]] = []
        for md_path in sorted(self.scoped_dir.glob("*.md")):
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            globs: list[str] = []
            domain = md_path.stem
            body = raw
            if raw.startswith("---"):
                parts = raw.split("---", 2)
                if len(parts) == 3:
                    try:
                        meta = yaml.safe_load(parts[1]) or {}
                    except yaml.YAMLError:
                        meta = {}
                    if isinstance(meta, dict):
                        globs = [str(g) for g in (meta.get("globs") or []) if str(g).strip()]
                        domain = str(meta.get("domain") or domain)
                    body = parts[2].strip()
            if globs and any(matches_any_glob(f, globs) for f in files):
                matched.append((domain, body[:max_chars_per_scope]))
        return matched

    def sync_project_jsonl_to_fts(self) -> int:
        """Auto-hydrate local SQLite FTS5 from git-tracked project JSONL logs on fresh machines."""
        self._init_fts_db()
        sources = (
            ("ledger", self.ledger_path),
            ("lessons", self.lessons_path),
        )
        inserted = 0
        with contextlib.closing(self._connect_db()) as conn, conn:
            for kind, path in sources:
                if not path.is_file():
                    continue
                stat = path.stat()
                source_key = f"{self.project_id}:{path.resolve().as_posix()}"
                row = conn.execute(
                    "SELECT size_bytes, mtime_ns FROM sync_state WHERE source_key = ?",
                    (source_key,),
                ).fetchone()
                if row and row[0] == stat.st_size and row[1] == stat.st_mtime_ns:
                    continue

                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if kind == "ledger":
                        proj = str(obj.get("project_id") or self.project_id)
                        cat = str(obj.get("category") or "historical_lesson")
                        title = str(obj.get("title") or "").strip()
                        content = str(obj.get("content") or "").strip()
                        tags_raw = obj.get("tags") or []
                        tag_str = ",".join(str(t) for t in tags_raw) if isinstance(tags_raw, list) else str(tags_raw)
                        created_at = str(obj.get("created_at") or dt.datetime.now(dt.timezone.utc).isoformat())
                        ep_id = str(obj.get("episode_id") or "").strip()
                        if not ep_id:
                            raw_key = f"{proj}:{cat}:{title}:{content}"
                            ep_id = "ep-" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
                    else:
                        proj = str(obj.get("project_id") or self.project_id)
                        cat = "structured_lesson"
                        pk = str(obj.get("pattern_key") or "lesson")
                        domain = str(obj.get("domain") or "general")
                        sev = str(obj.get("severity") or "P2").upper()
                        symptom = str(obj.get("symptom") or "").strip()
                        fix_pat = str(obj.get("fix_pattern") or "").strip()
                        root_cause = str(obj.get("root_cause") or "").strip()
                        src_task = str(obj.get("source_task") or "").strip()
                        title = f"{pk} ({src_task or domain})"
                        content = f"[{sev}][{domain}] {symptom} -> Fix: {fix_pat}"
                        if root_cause:
                            content += f" (Cause: {root_cause})"
                        tag_str = ",".join([domain, sev.lower(), pk])
                        created_at = str(obj.get("created_at") or dt.datetime.now(dt.timezone.utc).isoformat())
                        raw_key = f"{proj}:{cat}:{title}:{content}"
                        ep_id = "ep-" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]

                    if not title or not content:
                        continue
                    exists = conn.execute(
                        "SELECT 1 FROM episodes WHERE episode_id = ?", (ep_id,)
                    ).fetchone()
                    if not exists:
                        conn.execute(
                            "INSERT INTO episodes (episode_id, project_id, category, title, content, tags, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (ep_id, proj, cat, title, content, tag_str, created_at),
                        )
                        conn.execute(
                            "INSERT INTO episodes_fts (episode_id, project_id, category, title, content, tags) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (ep_id, proj, cat, title, content, tag_str),
                        )
                        inserted += 1

                conn.execute(
                    "INSERT INTO sync_state (source_key, size_bytes, mtime_ns) VALUES (?, ?, ?) "
                    "ON CONFLICT(source_key) DO UPDATE SET size_bytes = excluded.size_bytes, mtime_ns = excluded.mtime_ns",
                    (source_key, stat.st_size, stat.st_mtime_ns),
                )
        return inserted

    def search_episodes(
        self,
        query: str,
        *,
        project_only: bool = False,
        limit: int = 8,
    ) -> list[EpisodeHit]:
        """Full-text search across past sessions, bug fixes, and user corrections (0 idle tokens)."""
        self.sync_project_jsonl_to_fts()
        # Sanitize FTS5 query tokens safely into quoted terms
        tokens = [tok.replace('"', "") for tok in query.split() if tok.strip()]
        if not tokens:
            return []
        fts_expr = " OR ".join(f'"{t}"' for t in tokens)

        sql = (
            "SELECT e.episode_id, e.project_id, e.category, e.title, e.content, e.created_at "
            "FROM episodes_fts f JOIN episodes e ON e.episode_id = f.episode_id "
            "WHERE episodes_fts MATCH ? "
        )
        params: list[Any] = [fts_expr]
        if project_only:
            sql += "AND e.project_id = ? "
            params.append(self.project_id)
        sql += "ORDER BY bm25(episodes_fts) LIMIT ?"
        params.append(limit)

        with contextlib.closing(self._connect_db()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            EpisodeHit(
                episode_id=r[0],
                project_id=r[1],
                category=r[2],
                title=r[3],
                content=r[4],
                created_at=r[5],
            )
            for r in rows
        ]
