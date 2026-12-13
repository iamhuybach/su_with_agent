"""Adaptive 3-Tier Task Classifier and Deterministic Specialist Reviewer Router."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_kit.config.loader import LoadedConfig, ResolvedModel


def _strip_dot_slash(raw: str) -> str:
    norm = raw.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    norm = _strip_dot_slash(pattern)
    i = 0
    n = len(norm)
    out: list[str] = ["^"]
    while i < n:
        if norm[i : i + 3] == "**/":
            out.append("(?:.+/)?")
            i += 3
        elif norm[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif norm[i] == "*":
            out.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(norm[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def match_glob(rel_path: str, pattern: str) -> bool:
    """Cross-platform recursive glob matching supporting arbitrary `**` segments and dotfiles."""
    norm_path = _strip_dot_slash(rel_path)
    return bool(_glob_to_regex(pattern).match(norm_path))


def matches_any_glob(rel_path: str, patterns: list[str]) -> bool:
    return any(match_glob(rel_path, pat) for pat in patterns)


@dataclass(frozen=True)
class routed_reviewer:
    id: str
    agent_name: str
    alias: str
    model: str
    effort: str
    transport: str
    description: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class TierClassification:
    tier: int  # 0, 1, or 2
    tier_label: str
    risk_level: str  # low, medium, high, critical
    evidence_required: bool
    spec_required: bool
    architect_role: str | None
    architect_model: ResolvedModel | None
    adversarial_gate_required: bool
    adversarial_model: ResolvedModel | None
    routed_reviewers: tuple[routed_reviewer, ...]
    rationale: tuple[str, ...]


def route_reviewers(
    config: LoadedConfig,
    files: list[str],
    signals: list[str],
    tier: int,
) -> tuple[routed_reviewer, ...]:
    """Deterministically select specialist reviewers based on touched files, signals, and tier."""
    if tier == 0:
        return ()

    catalogue: dict[str, Any] = config.data.get("reviewers", {})
    signal_set = set(signals)
    selected: list[routed_reviewer] = []

    for rev_id, spec in catalogue.items():
        if not spec.get("enabled", True):
            continue
        reasons: list[str] = []
        globs: list[str] = spec.get("globs", [])
        rev_signals: list[str] = spec.get("signals", [])

        matched_files = [f for f in files if matches_any_glob(f, globs)]
        if matched_files:
            reasons.append(f"files({matched_files[0]})")

        matched_sigs = sorted(signal_set.intersection(rev_signals))
        if matched_sigs:
            reasons.append(f"signals({','.join(matched_sigs)})")

        if tier >= 2 and spec.get("always_on_tier2", False):
            reasons.append("tier2_mandatory")

        if reasons:
            resolved = config.resolve_alias(str(spec["alias"]))
            selected.append(
                routed_reviewer(
                    id=rev_id,
                    agent_name=str(spec.get("agent_name", rev_id)),
                    alias=resolved.alias,
                    model=resolved.model,
                    effort=resolved.effort,
                    transport=resolved.transport,
                    description=str(spec.get("description", "")),
                    reasons=tuple(reasons),
                )
            )

    # Guarantee at least one specialist reviewer on Tier 1/2 if state-correctness exists
    if not selected and tier >= 1 and "state-correctness-reviewer" in catalogue:
        spec = catalogue["state-correctness-reviewer"]
        if spec.get("enabled", True):
            resolved = config.resolve_alias(str(spec["alias"]))
            selected.append(
                routed_reviewer(
                    id="state-correctness-reviewer",
                    agent_name=str(spec.get("agent_name", "state-correctness-reviewer")),
                    alias=resolved.alias,
                    model=resolved.model,
                    effort=resolved.effort,
                    transport=resolved.transport,
                    description=str(spec.get("description", "")),
                    reasons=("fallback_baseline",),
                )
            )

    return tuple(selected)


def classify_change(
    config: LoadedConfig,
    *,
    files: list[str],
    signals: list[str] | None = None,
    behavior_change: bool = True,
    design_needed: bool | None = None,
    explicit_risk: str | None = None,
) -> TierClassification:
    """Classify a task into Tier 0 (Nano), Tier 1 (Standard/Opus), or Tier 2 (Complex/Fable)."""
    signals = sorted(set(signals or []))
    tiers_cfg = config.data.get("tiers", {})
    tier0_max = int(tiers_cfg.get("tier0_max_files", 2))
    tier2_min = int(tiers_cfg.get("tier2_min_files", 8))
    tier2_signals = set(tiers_cfg.get("tier2_signals", []))
    tier2_globs: list[str] = list(tiers_cfg.get("tier2_path_globs", []))

    rationale: list[str] = []
    matched_t2_sigs = sorted(set(signals).intersection(tier2_signals))
    matched_t2_files = [f for f in files if matches_any_glob(f, tier2_globs)]

    is_high_risk = explicit_risk in {"high", "critical"}
    if (
        is_high_risk
        or matched_t2_sigs
        or matched_t2_files
        or len(files) >= tier2_min
    ):
        tier = 2
        tier_label = "Tier 2 (Complex / High-Risk)"
        risk_level = explicit_risk if explicit_risk in {"high", "critical"} else "high"
        if is_high_risk:
            rationale.append(f"explicit risk={explicit_risk}")
        if matched_t2_sigs:
            rationale.append(f"tier2 signals: {', '.join(matched_t2_sigs)}")
        if matched_t2_files:
            rationale.append(f"critical paths touched ({len(matched_t2_files)} file(s))")
        if len(files) >= tier2_min:
            rationale.append(f"file count {len(files)} >= {tier2_min}")
    elif (
        not behavior_change
        and not signals
        and 0 < len(files) <= tier0_max
        and explicit_risk in {None, "low"}
        and not design_needed
    ):
        tier = 0
        tier_label = "Tier 0 (Nano / Hotfix)"
        risk_level = "low"
        rationale.append(
            f"<= {tier0_max} files, no behavior/contract change, zero risk signals -> zero YAML ceremony"
        )
    else:
        tier = 1
        tier_label = "Tier 1 (Standard Feature / Bugfix)"
        risk_level = explicit_risk or ("medium" if behavior_change or signals else "low")
        rationale.append("bounded feature/bugfix requiring structured tracking & parallel specialist review")

    evidence_required = (
        "data_evidence_required" in signals
        or "data_model_change" in signals
        or (tier == 2 and any(f.endswith((".ipynb", ".sql")) for f in files))
    )

    if tier == 0:
        spec_required = False
        arch_role = None
        arch_model = None
        adv_required = False
        adv_model = None
    elif tier == 1:
        spec_required = bool(
            design_needed
            if design_needed is not None
            else (len(files) >= 3 or "design_tradeoffs" in signals or "api_contract_change" in signals)
        )
        arch_role = "architect_tier1" if spec_required else None
        arch_model = config.resolve_role_model("architect_tier1") if spec_required else None
        adv_required = False
        adv_model = None
    else:
        spec_required = True
        arch_role = "architect_tier2"
        arch_model = config.resolve_role_model("architect_tier2")
        adv_required = True
        adv_model = config.resolve_role_model("adversarial_risk_gate")

    reviewers = route_reviewers(config, files, signals, tier)
    return TierClassification(
        tier=tier,
        tier_label=tier_label,
        risk_level=risk_level,
        evidence_required=evidence_required,
        spec_required=spec_required,
        architect_role=arch_role,
        architect_model=arch_model,
        adversarial_gate_required=adv_required,
        adversarial_model=adv_model,
        routed_reviewers=reviewers,
        rationale=tuple(rationale),
    )
