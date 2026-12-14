"""Tests for Native Antigravity Plugin manifests, Shared Linking, and Self-Contained Vendoring."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agent_kit.install.installer import (
    DEFAULT_GLOBAL_PLUGINS_ENTRY,
    InstallError,
    init_project,
    kit_repo_root,
    link_shared_plugins,
    run_doctor,
    vendor_self_contained,
)
from tests._compat import raises

ALLOWED_PLUGIN_JSON_KEYS = {
    "name",
    "description",
    "logo",
    "suggestedPrompts",
    "displayName",
    "version",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def test_shipped_plugins_conform_to_antigravity_spec() -> None:
    plugins_root = kit_repo_root() / "plugins"
    expected = {"ak-core", "ak-mission-control", "ak-pack-data-eng", "ak-pack-backend-jvm"}
    found = {p.name for p in plugins_root.iterdir() if p.is_dir()}
    assert expected == found

    for pack_name in expected:
        pdir = plugins_root / pack_name
        manifest = json.loads((pdir / "plugin.json").read_text(encoding="utf-8"))
        unknown = set(manifest) - ALLOWED_PLUGIN_JSON_KEYS
        assert not unknown, f"{pack_name}/plugin.json has unsupported keys: {unknown}"
        assert manifest["name"] == pack_name

        # Plugin rules/AGENTS.md (when present) must have NO YAML frontmatter and fit well under 24KB
        if (pdir / "rules" / "AGENTS.md").is_file():
            rules_md = (pdir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
            assert not rules_md.startswith("---"), f"{pack_name}/rules/AGENTS.md must not have frontmatter"
            assert len(rules_md.encode("utf-8")) < 8000

        if (pdir / "skills").is_dir():
            for skill_md in (pdir / "skills").glob("*/SKILL.md"):
                txt = skill_md.read_text(encoding="utf-8")
                assert txt.startswith("---\n") and "description:" in txt

        if (pdir / "agents").is_dir():
            for agent_md in (pdir / "agents").glob("*.md"):
                txt = agent_md.read_text(encoding="utf-8")
                assert "subagent: true" in txt
                assert any(f"model: {m}" in txt for m in ("flash", "pro", "inherit"))


def test_shared_link_and_vendored_install_modes(tmp_path: Path) -> None:
    # Mode 1: Shared Plugins link (portable default `~/.gemini/config/plugins` + relative MCP overrides)
    shared_repo = tmp_path / "shared_project"
    init_project(
        shared_repo,
        project_id="data-hub",
        project_name="Data Hub",
        packs=["ak-pack-data-eng"],
    )
    cfg_file = shared_repo / "agent-kit.yaml"
    cfg_file.write_text(
        cfg_file.read_text(encoding="utf-8")
        + "\nmcp:\n  postgres_readonly:\n    enabled: true\n    dsn_env: TEST_PG_URL\n",
        encoding="utf-8",
    )
    overrides_file = shared_repo / ".agents" / "postgres-mcp-overrides.txt"
    overrides_file.parent.mkdir(parents=True, exist_ok=True)
    overrides_file.write_text("pglast==8.7\n", encoding="utf-8")

    rep1 = link_shared_plugins(shared_repo)
    assert any(w.rel_path == ".agents/plugins.json" and w.action == "create" for w in rep1.writes)
    plugins_doc = json.loads((shared_repo / ".agents" / "plugins.json").read_text(encoding="utf-8"))
    assert plugins_doc["entries"][0]["path"] == DEFAULT_GLOBAL_PLUGINS_ENTRY

    mcp_doc = json.loads((shared_repo / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
    pg_args = mcp_doc["mcpServers"]["data-hub-postgres-readonly"]["args"]
    assert "--overrides" in pg_args
    assert ".agents/postgres-mcp-overrides.txt" in pg_args

    # Second run is 100% idempotent
    rep2 = link_shared_plugins(shared_repo)
    assert all(w.action == "unchanged" for w in rep2.writes)

    # Local-source mode resolves directly to the kit checkout and passes doctor without requiring global install
    rep_local = link_shared_plugins(shared_repo, use_local_source=True, force=True)
    assert any(w.rel_path == ".agents/plugins.json" and w.action == "update" for w in rep_local.writes)
    ok, msgs = run_doctor(shared_repo, global_home=tmp_path / "ghome")
    assert ok, msgs

    # Mode 2: Self-Contained Vendoring + No-Clobber protection + Portable Hook Runner
    team_repo = tmp_path / "team_project"
    init_project(
        team_repo,
        project_id="team-api",
        project_name="Team API",
        packs=["ak-pack-backend-jvm"],
    )
    vrep = vendor_self_contained(team_repo)
    assert (team_repo / ".agent-kit" / "lock.json").is_file()
    assert (team_repo / ".agents" / "plugins" / "ak-core" / "hooks.json").is_file()
    assert len(vrep.writes) > 15

    # Test portable vendored bootstrap executes safety_guard without relying on global site-packages
    proc = subprocess.run(
        [
            sys.executable,
            str(team_repo / ".agent-kit" / "run_module.py"),
            "agent_kit.hooks.safety_guard",
            "--runtime",
            "antigravity",
        ],
        input=json.dumps(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push"}}, "cwd": str(team_repo)}
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["decision"] == "deny"

    # Hand-edit a managed file -> re-running `vendor_self_contained` without `--force` must refuse to clobber
    agents_file = team_repo / "AGENTS.md"
    agents_file.write_text(agents_file.read_text(encoding="utf-8") + "\nCustom manual note\n", encoding="utf-8")
    with raises(InstallError, match="Refusing to clobber"):
        vendor_self_contained(team_repo, force=False)
