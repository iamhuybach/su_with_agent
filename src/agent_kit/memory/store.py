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

    def search_episodes(
        self,
        query: str,
        *,
        project_only: bool = False,
        limit: int = 8,
    ) -> list[EpisodeHit]:
        """Full-text search across past sessions, bug fixes, and user corrections (0 idle tokens)."""
        self._init_fts_db()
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
