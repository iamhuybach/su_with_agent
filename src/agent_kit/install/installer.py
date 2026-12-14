"""Dual-Mode Multi-Project Installer (`ak init`, `ak link`, `ak vendor`, `ak doctor`)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent_kit import __version__
from agent_kit.config.loader import CONFIG_FILENAME, LoadedConfig, load_config
from agent_kit.memory.store import MemoryStore


class InstallError(RuntimeError):
    """Raised on conflict, path escape, or broken source layout during installation."""


@dataclass(frozen=True)
class PlannedWrite:
    rel_path: str
    content: bytes
    action: str  # "create", "update", "unchanged", "conflict", "delete"


@dataclass(frozen=True)
class InstallReport:
    mode: str
    dry_run: bool
    writes: tuple[PlannedWrite, ...]


def kit_repo_root() -> Path:
    """Locate the root containing `plugins/` (works in source checkout or vendored `.agent-kit/src/` tree)."""
    here = Path(__file__).resolve()
    candidate = here.parents[3]
    if (candidate / "plugins" / "ak-core" / "plugin.json").is_file():
        return candidate
    if len(here.parents) > 4:
        vendored_repo = here.parents[4]
        if (vendored_repo / ".agents" / "plugins" / "ak-core" / "plugin.json").is_file():
            return vendored_repo
    raise InstallError(f"Cannot locate shipped `plugins/` directory relative to {here}.")


def plugins_root_dir() -> Path:
    root = kit_repo_root()
    if (root / "plugins" / "ak-core" / "plugin.json").is_file():
        return root / "plugins"
    return root / ".agents" / "plugins"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_starter_config(
    *,
    project_id: str,
    project_name: str,
    packs: list[str],
) -> str:
    enabled = ["ak-core", "ak-mission-control"] + [
        p for p in packs if p not in {"ak-core", "ak-mission-control"}
    ]
    doc: dict[str, Any] = {
        "schema_version": 1,
        "project": {
            "id": project_id,
            "name": project_name,
            "summary": "Managed with Agent Kit Adaptive 3-Tier Harness.",
            "invariants": [
                "Preserve idempotent state transitions and explicit schema/API contracts.",
            ],
        },
        "packs": {
            "enabled": enabled,
        },
        "language": {
            "machine": "en",
            "operator": "vi",
        },
        "model_aliases": {
            "main_orchestrator": {
                "transport": "antigravity_inline",
                "model": "gemini-pro",
                "effort": "high",
            },
            "architect_standard": {
                "transport": "claude_headless",
                "model": "claude-opus-5-5",
                "effort": "medium",
            },
            "architect_complex": {
                "transport": "claude_headless",
                "model": "claude-fable-5-2",
                "effort": "medium",
            },
            "reviewer_fast": {
                "transport": "antigravity_subagent",
                "model": "flash",
                "effort": "medium",
            },
            "reviewer_deep": {
                "transport": "antigravity_subagent",
                "model": "pro",
                "effort": "high",
            },
            "adversarial_gate": {
                "transport": "claude_headless",
                "model": "claude-fable-5-2",
                "effort": "medium",
            },
        },
    }
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def render_project_agents_md(config: LoadedConfig, *, cli_invocation: str = "python -m agent_kit") -> str:
    """Render a concise project-specific `AGENTS.md` containing ONLY project identity & invariants."""
    proj = config.data["project"]
    invariants = proj.get("invariants") or []
    lines = [
        f"# {proj['name']} — Project Invariants",
        "",
        f"Project ID: `{proj['id']}` | Enabled Packs: {', '.join(f'`{p}`' for p in config.data['packs']['enabled'])}",
    ]
    if proj.get("summary"):
        lines.extend(["", str(proj["summary"]).strip()])
    if invariants:
        lines.extend(["", "## Domain & Platform Invariants"])
        lines.extend(f"- {inv}" for inv in invariants)
    lines.extend(
        [
            "",
            "## Harness Commands",
            f"- Classify change tier: `{cli_invocation} classify --files <paths>`",
            f"- Slice large files (>20KB): `{cli_invocation} toc <path>` / `{cli_invocation} show <path> <anchor>`",
            f"- Local deterministic verification: `{cli_invocation} verify`",
            f"- Search project & operator memory: `{cli_invocation} memory search \"<query>\"`",
        ]
    )
    return "\n".join(lines) + "\n"


def init_project(
    target_root: Path,
    *,
    project_id: str,
    project_name: str,
    packs: list[str],
    force: bool = False,
) -> Path:
    """Initialize `agent-kit.yaml` and `.ai/memory/PROJECT_MEMORY.md` in `target_root`."""
    target_root = target_root.resolve()
    target_root.mkdir(parents=True, exist_ok=True)
    cfg_path = target_root / CONFIG_FILENAME
    if cfg_path.exists() and not force:
        raise InstallError(f"{cfg_path} already exists (pass --force to overwrite).")

    cfg_path.write_text(
        render_starter_config(project_id=project_id, project_name=project_name, packs=packs),
        encoding="utf-8",
    )
    store = MemoryStore(target_root, project_id=project_id)
    store.ensure_initialized()
    return cfg_path


def _validate_target_rel_path(target_root: Path, rel_path: str) -> Path:
    p = Path(rel_path)
    if (
        p.is_absolute()
        or p.drive
        or ".." in p.parts
        or not p.parts
        or p.parts[0].lower() == ".git"
    ):
        raise InstallError(f"Unsafe target path rejected: {rel_path!r}")
    dest = (target_root / p).resolve()
    if not dest.is_relative_to(target_root.resolve()):
        raise InstallError(f"Symlink/junction escape rejected for {rel_path!r}")
    return dest


def _plan_file(
    target_root: Path,
    rel_path: str,
    content: bytes,
    lock_hashes: dict[str, str],
    force: bool,
) -> PlannedWrite:
    dest = _validate_target_rel_path(target_root, rel_path)
    norm_rel = Path(rel_path).as_posix()
    new_hash = sha256_bytes(content)
    if not dest.exists():
        return PlannedWrite(norm_rel, content, "create")

    existing_bytes = dest.read_bytes()
    existing_hash = sha256_bytes(existing_bytes)
    if existing_hash == new_hash:
        return PlannedWrite(norm_rel, content, "unchanged")

    recorded_hash = lock_hashes.get(norm_rel)
    if recorded_hash is not None and recorded_hash != existing_hash and not force:
        return PlannedWrite(norm_rel, content, "conflict")
    if recorded_hash is None and not force:
        return PlannedWrite(norm_rel, content, "conflict")
    return PlannedWrite(norm_rel, content, "update")


def _load_lock_hashes(target_root: Path) -> dict[str, str]:
    lock_file = target_root / ".agent-kit" / "lock.json"
    if not lock_file.is_file():
        return {}
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        return dict(data.get("files", {}))
    except Exception:
        return {}


def _apply_plan(
    target_root: Path,
    planned: list[PlannedWrite],
    *,
    prior_lock: dict[str, str],
    mode: str,
    dry_run: bool,
    force: bool,
    write_lock: bool,
) -> InstallReport:
    new_paths = {p.rel_path for p in planned}
    full_plan = list(planned)

    # Clean up stale files managed by a prior install mode (e.g. switching `link` <-> `vendor`)
    for old_rel, old_hash in sorted(prior_lock.items()):
        if old_rel in new_paths:
            continue
        old_dest = _validate_target_rel_path(target_root, old_rel)
        if not old_dest.is_file():
            continue
        actual_hash = sha256_bytes(old_dest.read_bytes())
        if actual_hash != old_hash and not force:
            full_plan.append(PlannedWrite(old_rel, b"", "conflict"))
        else:
            full_plan.append(PlannedWrite(old_rel, b"", "delete"))

    conflicts = [p.rel_path for p in full_plan if p.action == "conflict"]
    if conflicts:
        raise InstallError(
            f"Refusing to clobber modified/unmanaged file(s): {conflicts}. Pass --force to overwrite."
        )

    if not dry_run:
        lock_hashes: dict[str, str] = {}
        for item in full_plan:
            dest = _validate_target_rel_path(target_root, item.rel_path)
            if item.action == "delete":
                dest.unlink(missing_ok=True)
                # Prune empty directories under `.agents` / `.agent-kit`
                parent = dest.parent
                while parent != target_root and parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
                continue
            if item.action in {"create", "update"}:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(item.content)
            lock_hashes[item.rel_path] = sha256_bytes(item.content)

        if write_lock:
            lock_path = target_root / ".agent-kit" / "lock.json"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_payload = {
                "kit_version": __version__,
                "mode": mode,
                "files": lock_hashes,
            }
            lock_path.write_text(json.dumps(lock_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return InstallReport(mode=mode, dry_run=dry_run, writes=tuple(full_plan))


DEFAULT_GLOBAL_PLUGINS_ENTRY = "~/.gemini/config/plugins"


def _format_plugins_entry_path(src_plugins: Path) -> str:
    """Format `plugins.json` entry path safely across Windows drives (`D:/...`), `~/...`, and POSIX (`/…`)."""
    home = Path.home().resolve()
    try:
        rel_to_home = src_plugins.relative_to(home).as_posix()
        return f"~/{rel_to_home}"
    except ValueError:
        posix_abs = src_plugins.as_posix()
        if src_plugins.drive:
            # Windows absolute drive path (`D:/...`) — never prepend `/` (`/D:/...` is invalid on Win32/Go)
            return posix_abs
        return posix_abs if posix_abs.startswith("/") else f"/{posix_abs}"


def link_shared_plugins(
    target_root: Path,
    *,
    plugins_source_dir: Path | None = None,
    use_local_source: bool = False,
    include_claude_shim: bool = True,
    dry_run: bool = False,
    force: bool = False,
) -> InstallReport:
    """Mode 1 (Shared Plugins): Keep target repo ultra-clean with portable `.agents/plugins.json`.

    By default emits `"~/.gemini/config/plugins"` (populated via `ak install-global`) so target
    repositories stay 100% portable across machines and OSes with zero hardcoded drive paths.
    Pass `use_local_source=True` or `plugins_source_dir=...` to point directly at a local checkout.
    """
    target_root = target_root.resolve()
    cfg = load_config(target_root)
    if plugins_source_dir is not None:
        plugins_entry_path = _format_plugins_entry_path(plugins_source_dir.resolve())
    elif use_local_source:
        plugins_entry_path = _format_plugins_entry_path(plugins_root_dir().resolve())
    else:
        plugins_entry_path = DEFAULT_GLOBAL_PLUGINS_ENTRY
    enabled_packs: list[str] = list(cfg.data["packs"]["enabled"])
    lock_hashes = _load_lock_hashes(target_root)

    plugins_manifest = {
        "entries": [
            {
                "path": plugins_entry_path,
                "include_only": enabled_packs,
            }
        ]
    }

    planned: list[PlannedWrite] = [
        _plan_file(
            target_root,
            ".agents/plugins.json",
            (json.dumps(plugins_manifest, indent=2) + "\n").encode("utf-8"),
            lock_hashes,
            force,
        ),
        _plan_file(
            target_root,
            "AGENTS.md",
            render_project_agents_md(cfg).encode("utf-8"),
            lock_hashes,
            force,
        ),
    ]

    pg_mcp = cfg.data.get("mcp", {}).get("postgres_readonly", {})
    if pg_mcp.get("enabled"):
        dsn_env = pg_mcp.get("dsn_env", "AK_POSTGRES_READONLY_URL")
        mcp_args = ["--from", "postgres-mcp==0.3.0", "postgres-mcp", "--access-mode=restricted"]
        overrides_rel = ".agents/postgres-mcp-overrides.txt"
        if (target_root / overrides_rel).is_file():
            mcp_args = [
                "--with",
                "mcp==1.30.0",
                "--overrides",
                overrides_rel,
                *mcp_args,
            ]
        mcp_doc = {
            "mcpServers": {
                f"{cfg.data['project']['id']}-postgres-readonly": {
                    "command": "uvx",
                    "args": mcp_args,
                    "env": {"DATABASE_URI": f"${{{dsn_env}}}"},
                }
            }
        }
        planned.append(
            _plan_file(
                target_root,
                ".agents/mcp_config.json",
                (json.dumps(mcp_doc, indent=2) + "\n").encode("utf-8"),
                lock_hashes,
                force,
            )
        )

    if include_claude_shim:
        existing_claude: dict[str, Any] = {
            "$schema": "https://json.schemastore.org/claude-code-settings.json",
        }
        claude_path = target_root / ".claude" / "settings.json"
        if claude_path.is_file():
            try:
                loaded_c = json.loads(claude_path.read_text(encoding="utf-8"))
                if isinstance(loaded_c, dict):
                    existing_claude = loaded_c
            except Exception:
                pass
        perms = existing_claude.get("permissions")
        if isinstance(perms, dict) and isinstance(perms.get("allow"), list):
            if "Edit(/.ai/tasks/*/spec.md)" not in perms["allow"]:
                perms["allow"].append("Edit(/.ai/tasks/*/spec.md)")
        existing_claude.setdefault("hooks", {})["PreToolUse"] = [
            {
                "matcher": "Bash|Edit|Write|NotebookEdit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python -m agent_kit.hooks.safety_guard --runtime claude",
                    }
                ],
            }
        ]
        planned.append(
            _plan_file(
                target_root,
                ".claude/settings.json",
                (json.dumps(existing_claude, indent=2) + "\n").encode("utf-8"),
                lock_hashes,
                force,
            )
        )

    report = _apply_plan(
        target_root,
        planned,
        prior_lock=lock_hashes,
        mode="shared-link",
        dry_run=dry_run,
        force=force,
        write_lock=True,
    )
    if not dry_run:
        MemoryStore(target_root, project_id=cfg.data["project"]["id"]).ensure_initialized()
    return report


def vendor_self_contained(
    target_root: Path,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> InstallReport:
    """Mode 2 (Self-Contained Vendoring): Copy enabled plugins + `agent_kit` runtime into target repo."""
    target_root = target_root.resolve()
    cfg = load_config(target_root)
    kroot = kit_repo_root()
    p_root = plugins_root_dir()
    enabled_packs: list[str] = list(cfg.data["packs"]["enabled"])
    lock_hashes = _load_lock_hashes(target_root)
    planned: list[PlannedWrite] = []

    pkg_src = (
        (kroot / "src" / "agent_kit")
        if (kroot / "src" / "agent_kit").is_dir()
        else (kroot / ".agent-kit" / "src" / "agent_kit")
    )
    for py_file in sorted(pkg_src.rglob("*.py")):
        rel_in_pkg = py_file.relative_to(pkg_src.parent).as_posix()
        planned.append(
            _plan_file(
                target_root,
                f".agent-kit/src/{rel_in_pkg}",
                py_file.read_bytes(),
                lock_hashes,
                force,
            )
        )

    hook_bootstrap = (
        '"""Portable bootstrap for vendored Agent Kit hooks, MCP servers, and CLI."""\n'
        "import importlib, sys\n"
        "from pathlib import Path\n"
        "ROOT = Path(__file__).resolve().parent / 'src'\n"
        "sys.path.insert(0, str(ROOT))\n"
        "mod_name = sys.argv[1]\n"
        "sys.argv = [mod_name, *sys.argv[2:]]\n"
        "mod = importlib.import_module(mod_name)\n"
        "raise SystemExit(mod.main())\n"
    ).encode("utf-8")
    planned.append(_plan_file(target_root, ".agent-kit/run_module.py", hook_bootstrap, lock_hashes, force))

    # Works regardless of whether the host executes with CWD = <repo_root> or `.agents/plugins/<pack>/`
    cwd_agnostic_runner = (
        'python -c "import pathlib,runpy,sys; '
        "p=next((d/\x27.agent-kit/run_module.py\x27 for d in [pathlib.Path.cwd(),*pathlib.Path.cwd().parents] if (d/\x27.agent-kit/run_module.py\x27).is_file())); "
        'sys.argv=[str(p),*sys.argv[1:]]; runpy.run_path(str(p),run_name=\x27__main__\x27)" '
    )

    for pack_id in enabled_packs:
        pack_dir = p_root / pack_id
        if not pack_dir.is_dir():
            raise InstallError(f"Plugin directory missing: {pack_dir}")
        for fpath in sorted(pack_dir.rglob("*")):
            if not fpath.is_file():
                continue
            sub_rel = fpath.relative_to(pack_dir).as_posix()
            raw = fpath.read_bytes()
            if sub_rel == "hooks.json":
                text = raw.decode("utf-8").replace("python -m ", cwd_agnostic_runner)
                raw = text.encode("utf-8")
            elif sub_rel == "mcp_config.json":
                # Rewrite `python -m agent_kit.ui.mcp_server` to vendored runner
                mcp_obj = json.loads(raw.decode("utf-8"))
                for srv in mcp_obj.get("mcpServers", {}).values():
                    args_list = srv.get("args", [])
                    if len(args_list) >= 2 and args_list[0] == "-m":
                        srv["args"] = ["../../../.agent-kit/run_module.py", *args_list[1:]]
                raw = (json.dumps(mcp_obj, indent=2) + "\n").encode("utf-8")
            planned.append(
                _plan_file(
                    target_root,
                    f".agents/plugins/{pack_id}/{sub_rel}",
                    raw,
                    lock_hashes,
                    force,
                )
            )

    planned.append(
        _plan_file(
            target_root,
            "AGENTS.md",
            render_project_agents_md(
                cfg, cli_invocation="python .agent-kit/run_module.py agent_kit.cli"
            ).encode("utf-8"),
            lock_hashes,
            force,
        )
    )

    report = _apply_plan(
        target_root,
        planned,
        prior_lock=lock_hashes,
        mode="vendored",
        dry_run=dry_run,
        force=force,
        write_lock=True,
    )
    if not dry_run:
        MemoryStore(target_root, project_id=cfg.data["project"]["id"]).ensure_initialized()
    return report


def _force_remove_readonly(func: Any, path: str, _: Any) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def install_global_plugins(global_plugins_dir: Path | None = None) -> list[Path]:
    """Sync shipped plugins into `~/.gemini/config/plugins/` safely under live Windows directory watchers."""
    dest_root = (global_plugins_dir or (Path.home() / ".gemini" / "config" / "plugins")).resolve()
    src_root = plugins_root_dir().resolve()
    if dest_root == src_root:
        raise InstallError("Global destination directory cannot equal source plugins directory.")
    dest_root.mkdir(parents=True, exist_ok=True)

    # Clean up any interrupted staging directories
    for leftover in dest_root.glob(".stage-*"):
        shutil.rmtree(leftover, ignore_errors=True)

    installed: list[Path] = []
    for pack_dir in sorted(src_root.iterdir()):
        if not (pack_dir / "plugin.json").is_file():
            continue
        target = dest_root / pack_dir.name
        if target.is_dir():
            # Remove stale files no longer present in source without breaking open directory handles
            src_rels = {p.relative_to(pack_dir) for p in pack_dir.rglob("*") if p.is_file()}
            for existing in sorted(target.rglob("*"), reverse=True):
                if existing.is_file() and existing.relative_to(target) not in src_rels:
                    os.chmod(existing, stat.S_IWRITE)
                    existing.unlink(missing_ok=True)
        shutil.copytree(pack_dir, target, dirs_exist_ok=True)
        installed.append(target)
    return installed


def run_doctor(repo_root: Path, global_home: Path | None = None) -> tuple[bool, list[str]]:
    """Comprehensive health check of config, dynamic aliases, plugin resolution, and memory bounds."""
    repo_root = repo_root.resolve()
    messages: list[str] = []
    ok = True

    try:
        cfg = load_config(repo_root)
        messages.append(
            f"[PASS] Config loaded (`project.id={cfg.data['project']['id']}`, packs={cfg.data['packs']['enabled']})"
        )
    except Exception as exc:
        return False, [f"[FAIL] Configuration invalid: {exc}"]

    uses_claude_cli = False
    for role_name in cfg.data.get("roles", {}):
        resolved = cfg.resolve_role_model(role_name)
        if resolved.transport == "claude_headless":
            uses_claude_cli = True
        messages.append(
            f"[PASS] Role `{role_name}` -> alias `{resolved.alias}` ({resolved.transport}: `{resolved.model}` / `{resolved.effort}`)"
        )

    if uses_claude_cli:
        try:
            from agent_kit.runner.transports import discover_cli_binary

            claude_exe = discover_cli_binary("claude")
            messages.append(f"[PASS] External Claude Code CLI binary verified: `{claude_exe}`")
        except Exception as exc:
            messages.append(f"[WARN] External Claude Code CLI binary not found on PATH/extensions: {exc}")

    enabled_packs: list[str] = list(cfg.data["packs"]["enabled"])
    plugins_json = repo_root / ".agents" / "plugins.json"
    plugins_dir = repo_root / ".agents" / "plugins"
    if plugins_json.is_file():
        try:
            pdata = json.loads(plugins_json.read_text(encoding="utf-8"))
            entries = pdata.get("entries", [])
            if not entries:
                ok = False
                messages.append("[FAIL] `.agents/plugins.json` has no `entries`")
            for ent in entries:
                raw_p = str(ent.get("path", ""))
                epath = (
                    Path(raw_p).expanduser()
                    if (raw_p.startswith("~/") or Path(raw_p).is_absolute() or Path(raw_p).drive)
                    else (repo_root / raw_p)
                )
                if not epath.is_dir():
                    ok = False
                    hint = " (run `ak install-global` on this machine)" if raw_p == DEFAULT_GLOBAL_PLUGINS_ENTRY else ""
                    messages.append(f"[FAIL] `.agents/plugins.json` path missing on disk: {epath}{hint}")
                else:
                    missing_packs = [
                        pk for pk in enabled_packs if not (epath / pk / "plugin.json").is_file()
                    ]
                    if missing_packs:
                        ok = False
                        hint = " (run `ak install-global` to sync plugins)" if raw_p == DEFAULT_GLOBAL_PLUGINS_ENTRY else ""
                        messages.append(f"[FAIL] Missing plugin manifests under {epath}: {missing_packs}{hint}")
                    else:
                        messages.append(f"[PASS] Shared plugins verified at `{epath}`")
        except Exception as exc:
            ok = False
            messages.append(f"[FAIL] Corrupt `.agents/plugins.json`: {exc}")
    elif plugins_dir.is_dir():
        missing_v = [pk for pk in enabled_packs if not (plugins_dir / pk / "plugin.json").is_file()]
        if missing_v:
            ok = False
            messages.append(f"[FAIL] Missing vendored plugins: {missing_v}")
        else:
            messages.append("[PASS] Vendored `.agents/plugins/` verified")
    else:
        messages.append(
            "[WARN] Neither `.agents/plugins.json` nor `.agents/plugins/` found (run `ak link` or `ak vendor`)"
        )

    mem_cfg = cfg.data.get("memory", {})
    store = MemoryStore(
        repo_root,
        project_id=cfg.data["project"]["id"],
        global_home=global_home,
        user_max_chars=int(mem_cfg.get("user_max_chars", 1500)),
        project_max_chars=int(mem_cfg.get("project_max_chars", 2500)),
    )
    if store.user_md_path.is_file():
        ulen = len(store.user_md_path.read_text(encoding="utf-8"))
        if ulen > store.user_max_chars:
            ok = False
            messages.append(f"[FAIL] USER.md length {ulen} exceeds cap {store.user_max_chars}")
        else:
            messages.append(f"[PASS] USER.md within budget ({ulen}/{store.user_max_chars} chars)")
    if store.project_md_path.is_file():
        plen = len(store.project_md_path.read_text(encoding="utf-8"))
        if plen > store.project_max_chars:
            ok = False
            messages.append(f"[FAIL] PROJECT_MEMORY.md length {plen} exceeds cap {store.project_max_chars}")
        else:
            messages.append(f"[PASS] PROJECT_MEMORY.md within budget ({plen}/{store.project_max_chars} chars)")

    return ok, messages
