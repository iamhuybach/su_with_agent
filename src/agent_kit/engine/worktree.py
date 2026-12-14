from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


class WorktreeError(RuntimeError):
    pass


SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,60}$")


@dataclass(frozen=True)
class WorktreeEntry:
    path: str
    head: str
    branch: str


def _run_git(repo_root: Path, args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def parse_worktree_porcelain(output: str) -> list[WorktreeEntry]:
    entries: list[WorktreeEntry] = []
    cur_path = ""
    cur_head = ""
    cur_branch = ""
    for line in output.splitlines() + [""]:
        if not line.strip():
            if cur_path:
                entries.append(WorktreeEntry(cur_path, cur_head, cur_branch or "detached"))
                cur_path = cur_head = cur_branch = ""
            continue
        if line.startswith("worktree "):
            cur_path = line.split(" ", 1)[1].strip()
        elif line.startswith("HEAD "):
            cur_head = line.split(" ", 1)[1].strip()[:12]
        elif line.startswith("branch "):
            cur_branch = line.split(" ", 1)[1].strip().removeprefix("refs/heads/")
    return entries


def list_worktrees(repo_root: Path) -> list[WorktreeEntry]:
    rc, out, err = _run_git(repo_root, ["worktree", "list", "--porcelain"])
    if rc != 0:
        raise WorktreeError(err.strip() or "Failed to list git worktrees.")
    return parse_worktree_porcelain(out)


def create_worktree(repo_root: Path, slug: str, *, base_ref: str = "HEAD") -> Path:
    if not SLUG_RE.fullmatch(slug):
        raise WorktreeError(f"Invalid worktree slug {slug!r}; expected lowercase alphanumeric/kebab.")
    target_dir = (repo_root.parent / f"{repo_root.name}-wt-{slug}").resolve()
    branch = f"task/{slug}"
    rc, _, err = _run_git(repo_root, ["worktree", "add", "-b", branch, str(target_dir), base_ref])
    if rc != 0:
        raise WorktreeError(err.strip() or f"Failed to create worktree at {target_dir}")
    return target_dir


def remove_worktree(repo_root: Path, slug: str) -> Path:
    if not SLUG_RE.fullmatch(slug):
        raise WorktreeError(f"Invalid worktree slug {slug!r}.")
    target_dir = (repo_root.parent / f"{repo_root.name}-wt-{slug}").resolve()
    rc, _, err = _run_git(repo_root, ["worktree", "remove", str(target_dir)])
    if rc != 0:
        raise WorktreeError(err.strip() or f"Failed to remove worktree {target_dir}")
    return target_dir
