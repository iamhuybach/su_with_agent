"""Layered configuration loader and strict semantic validator."""

from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent_kit.config.defaults import PACK_OVERLAYS, fresh_defaults

CONFIG_FILENAME = "agent-kit.yaml"
VALID_TRANSPORTS = {
    "antigravity_inline",
    "antigravity_subagent",
    "antigravity_headless",
    "claude_headless",
}
VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}
VALID_WRITES = {"code", "artifact", "none"}


class ConfigError(ValueError):
    """Raised when `agent-kit.yaml` fails schema or semantic validation."""


@dataclass(frozen=True)
class ResolvedModel:
    alias: str
    transport: str
    model: str
    effort: str


@dataclass(frozen=True)
class LoadedConfig:
    repo_root: Path
    config_path: Path | None
    raw_digest: str
    data: dict[str, Any]

    def resolve_alias(self, alias_name: str) -> ResolvedModel:
        aliases = self.data.get("model_aliases", {})
        if alias_name not in aliases:
            raise ConfigError(f"Unknown model alias {alias_name!r}. Defined: {sorted(aliases)}")
        entry = aliases[alias_name]
        return ResolvedModel(
            alias=alias_name,
            transport=str(entry["transport"]),
            model=str(entry["model"]),
            effort=str(entry.get("effort", "medium")),
        )

    def resolve_role_model(self, role_name: str) -> ResolvedModel:
        roles = self.data.get("roles", {})
        if role_name not in roles:
            raise ConfigError(f"Unknown role {role_name!r}. Defined: {sorted(roles)}")
        return self.resolve_alias(str(roles[role_name]["alias"]))


PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,48}$")
REQUIRED_ROLE_KEYS = {"main", "architect_tier1", "architect_tier2", "adversarial_risk_gate"}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Deterministically merge configuration layers."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if value is None and isinstance(result.get(key), (dict, list)):
            continue
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        elif isinstance(value, list) and isinstance(result.get(key), list):
            # Union lists for globs/signals/packs while preserving order, except explicit replacement lists
            if key in {"invariants", "command"}:
                result[key] = copy.deepcopy(value)
            else:
                merged = list(result[key])
                for item in value:
                    if item not in merged:
                        merged.append(copy.deepcopy(item))
                result[key] = merged
        else:
            result[key] = copy.deepcopy(value)
    return result


def validate_config(data: dict[str, Any]) -> None:
    """Enforce top-level invariants (I-05 single writer, valid aliases, schema version)."""
    if data.get("schema_version") != 1:
        raise ConfigError(
            f"Unsupported schema_version: {data.get('schema_version')!r} (expected 1)."
        )

    project = data.get("project")
    if not isinstance(project, dict) or not project.get("id") or not project.get("name"):
        raise ConfigError("`project.id` and `project.name` are required.")
    if not PROJECT_ID_RE.fullmatch(str(project["id"])):
        raise ConfigError(
            f"Invalid `project.id` {project['id']!r}: must match ^[a-z][a-z0-9_-]{{1,48}}$."
        )

    packs = data.get("packs", {}).get("enabled", [])
    if not isinstance(packs, list) or "ak-core" not in packs:
        raise ConfigError("`packs.enabled` must include 'ak-core'.")
    for pack_id in packs:
        if pack_id not in PACK_OVERLAYS:
            raise ConfigError(
                f"Unknown pack {pack_id!r}. Available shipped packs: {sorted(PACK_OVERLAYS)}"
            )

    aliases = data.get("model_aliases", {})
    if not isinstance(aliases, dict) or not aliases:
        raise ConfigError("`model_aliases` must be a non-empty mapping.")
    for alias_name, spec in aliases.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"Model alias {alias_name!r} must be a mapping.")
        transport = spec.get("transport")
        model = spec.get("model")
        effort = spec.get("effort", "medium")
        if transport not in VALID_TRANSPORTS:
            raise ConfigError(
                f"Alias {alias_name!r} has invalid transport {transport!r}. Allowed: {sorted(VALID_TRANSPORTS)}"
            )
        if not isinstance(model, str) or not model.strip():
            raise ConfigError(f"Alias {alias_name!r} must specify a non-empty `model` string.")
        if effort not in VALID_EFFORTS:
            raise ConfigError(
                f"Alias {alias_name!r} has invalid effort {effort!r}. Allowed: {sorted(VALID_EFFORTS)}"
            )

    roles = data.get("roles", {})
    if not isinstance(roles, dict) or not REQUIRED_ROLE_KEYS.issubset(roles.keys()):
        missing_r = sorted(REQUIRED_ROLE_KEYS - set(roles.keys() if isinstance(roles, dict) else []))
        raise ConfigError(f"Missing required roles in config: {missing_r}")
    code_writers: list[str] = []
    for role_name, rspec in roles.items():
        if not isinstance(rspec, dict):
            raise ConfigError(f"Role {role_name!r} must be a mapping.")
        alias = rspec.get("alias")
        if alias not in aliases:
            raise ConfigError(f"Role {role_name!r} references undefined model alias {alias!r}.")
        writes = rspec.get("writes")
        if writes not in VALID_WRITES:
            raise ConfigError(f"Role {role_name!r} has invalid `writes` mode {writes!r}.")
        if writes == "code":
            code_writers.append(role_name)
        if writes == "artifact" and not rspec.get("artifact"):
            raise ConfigError(f"Role {role_name!r} with `writes: artifact` must declare `artifact`.")

    if len(code_writers) != 1:
        raise ConfigError(
            f"Single-writer invariant violated: expected exactly 1 role with `writes: code`, got {code_writers}."
        )

    for rev_id, rev_spec in data.get("reviewers", {}).items():
        if not isinstance(rev_spec, dict):
            raise ConfigError(f"Reviewer {rev_id!r} must be a mapping.")
        if rev_spec.get("enabled", True):
            alias = rev_spec.get("alias")
            if alias not in aliases:
                raise ConfigError(
                    f"Reviewer {rev_id!r} references undefined model alias {alias!r}."
                )


def load_config(repo_root: Path, explicit_path: Path | None = None) -> LoadedConfig:
    """Load and merge defaults -> enabled domain packs -> project `agent-kit.yaml`."""
    repo_root = repo_root.resolve()
    cfg_path = (explicit_path or (repo_root / CONFIG_FILENAME)).resolve()

    raw_project: dict[str, Any] = {}
    raw_bytes = b""
    if cfg_path.is_file():
        raw_bytes = cfg_path.read_bytes()
        try:
            loaded = yaml.safe_load(raw_bytes.decode("utf-8-sig")) or {}
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ConfigError(f"Failed to parse {cfg_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"{cfg_path} must contain a top-level YAML mapping.")
        raw_project = loaded
        actual_cfg_path: Path | None = cfg_path
    else:
        if explicit_path is not None:
            raise ConfigError(f"Configuration file not found: {explicit_path}")
        actual_cfg_path = None

    merged = fresh_defaults()

    # Determine packs requested by project config (always prepend ak-core)
    requested_packs = (
        raw_project.get("packs", {}).get("enabled")
        if isinstance(raw_project.get("packs"), dict)
        else None
    )
    enabled_packs = ["ak-core"]
    if isinstance(requested_packs, list):
        for pack_id in requested_packs:
            if pack_id not in enabled_packs:
                enabled_packs.append(pack_id)

    for pack_id in enabled_packs:
        if pack_id not in PACK_OVERLAYS:
            raise ConfigError(
                f"Unknown pack {pack_id!r}. Available shipped packs: {sorted(PACK_OVERLAYS)}"
            )
        merged = deep_merge(merged, PACK_OVERLAYS[pack_id])

    if raw_project:
        merged = deep_merge(merged, raw_project)
    merged["packs"]["enabled"] = enabled_packs

    validate_config(merged)
    digest = hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else "defaults"
    return LoadedConfig(
        repo_root=repo_root,
        config_path=actual_cfg_path,
        raw_digest=digest,
        data=merged,
    )
