"""Core defaults, domain pack overlays, dynamic model aliases, and bilingual templates."""

from __future__ import annotations

import copy
from typing import Any

CORE_SIGNALS: tuple[str, ...] = (
    "stateful_logic",
    "concurrency",
    "retry_recovery",
    "partial_failure",
    "transaction_boundaries",
    "event_ordering",
    "idempotency",
    "distributed_behavior",
    "cross_system",
    "design_tradeoffs",
    "cross_state_impact",
    "runtime_proof_required",
    "data_evidence_required",
    "data_model_change",
    "api_contract_change",
    "security_sensitive",
)

CORE_DEFAULTS: dict[str, Any] = {
    "schema_version": 1,
    "project": {
        "id": "default-project",
        "name": "Default Project",
        "summary": "",
        "invariants": [],
    },
    "packs": {
        "enabled": ["ak-core"],
        "local": [],
    },
    "language": {
        "machine": "en",
        "operator": "vi",
    },
    "model_aliases": {
        # Antigravity (Gemini) leads daily orchestration & implementation
        "main_orchestrator": {
            "transport": "antigravity_inline",
            "model": "gemini-pro",
            "effort": "high",
        },
        # Claude Code Opus handles Tier 1 (small/medium design tasks)
        "architect_standard": {
            "transport": "claude_headless",
            "model": "claude-opus-5-5",
            "effort": "medium",
        },
        # Claude Code Fable handles Tier 2 (complex architecture / grain / CDC / cross-system)
        "architect_complex": {
            "transport": "claude_headless",
            "model": "claude-fable-5-2",
            "effort": "medium",
        },
        # Parallel Specialist Subagents inside Antigravity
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
        # Cross-model adversarial risk gate challenges Gemini-written code using Claude Fable
        "adversarial_gate": {
            "transport": "claude_headless",
            "model": "claude-fable-5-2",
            "effort": "medium",
        },
    },
    "roles": {
        "main": {
            "alias": "main_orchestrator",
            "writes": "code",
            "timeout_seconds": 1800,
        },
        "architect_tier1": {
            "alias": "architect_standard",
            "writes": "artifact",
            "artifact": "spec.md",
            "timeout_seconds": 900,
        },
        "architect_tier2": {
            "alias": "architect_complex",
            "writes": "artifact",
            "artifact": "spec.md",
            "timeout_seconds": 1800,
        },
        "specialist_review": {
            "alias": "reviewer_deep",
            "writes": "none",
            "timeout_seconds": 900,
        },
        "adversarial_risk_gate": {
            "alias": "adversarial_gate",
            "writes": "artifact",
            "artifact": "reviews/adversarial-risk.json",
            "timeout_seconds": 1800,
        },
    },
    "tiers": {
        "tier0_max_files": 2,
        "tier2_min_files": 8,
        "tier2_signals": [
            "data_model_change",
            "cross_system",
            "cross_state_impact",
            "transaction_boundaries",
            "concurrency",
            "retry_recovery",
            "security_sensitive",
        ],
        "tier2_path_globs": [],
    },
    "reviewers": {
        "state-correctness-reviewer": {
            "enabled": True,
            "alias": "reviewer_deep",
            "agent_name": "state-correctness-reviewer",
            "description": "State transitions, idempotency, retry/recovery, partial failure, and concurrency invariants.",
            "globs": [],
            "signals": [
                "stateful_logic",
                "concurrency",
                "retry_recovery",
                "partial_failure",
                "transaction_boundaries",
                "event_ordering",
                "idempotency",
                "cross_state_impact",
            ],
            "always_on_tier2": True,
        },
        "security-risk-reviewer": {
            "enabled": True,
            "alias": "reviewer_fast",
            "agent_name": "adversarial-risk-reviewer",
            "description": "Secrets, injection surfaces, PII exposure, unsafe defaults, and cross-component blast radius.",
            "globs": ["**/*.env*", "**/Dockerfile*", "**/docker-compose*.yml"],
            "signals": ["security_sensitive", "cross_system"],
            "always_on_tier2": False,
        },
    },
    "verify": {
        "exclude_globs": [".ai/**", ".git/**", "**/__pycache__/**", "**/.pytest_cache/**"],
        "lanes": {
            "json_syntax": {
                "enabled": True,
                "kind": "builtin_json",
                "globs": ["**/*.json"],
            },
            "toml_syntax": {
                "enabled": True,
                "kind": "builtin_toml",
                "globs": ["**/*.toml"],
            },
            "secret_scan": {
                "enabled": True,
                "kind": "builtin_secrets",
                "globs": ["**/*"],
            },
            "python_ast": {
                "enabled": True,
                "kind": "builtin_python_ast",
                "globs": ["**/*.py"],
            },
            "python_ruff": {
                "enabled": False,
                "kind": "command",
                "globs": ["**/*.py"],
                "command": ["{python}", "-X", "utf8", "-m", "ruff", "check", "{files}"],
            },
            "python_pytest": {
                "enabled": False,
                "kind": "command",
                "globs": ["**/*.py", "tests/**"],
                "command": ["{python}", "-X", "utf8", "-m", "pytest", "-q"],
                "required_files": ["tests"],
            },
        },
    },
    "probes": {
        "max_rows": 50,
        "sources": {
            "git_local": {
                "kind": "git",
            }
        },
    },
    "memory": {
        "user_max_chars": 1500,
        "project_max_chars": 2500,
        "scoped_max_chars": 1500,
        "proposal_ttl_days": 14,
        "require_approval": True,
        "skill_synthesis_min_occurrences": 2,
    },
    "safety": {
        "protected_read_only_paths": [],
        "extra_denied_command_patterns": [],
        "forbidden_context_globs": [".ai/.tmp/**"],
    },
    "mcp": {
        "postgres_readonly": {
            "enabled": False,
            "dsn_env": "AK_POSTGRES_READONLY_URL",
        }
    },
}


PACK_OVERLAYS: dict[str, dict[str, Any]] = {
    "ak-core": {},
    "ak-mission-control": {},
    "ak-pack-data-eng": {
        "tiers": {
            "tier2_path_globs": [
                "pipelines/**/*.json",
                "**/ddl/**/*.sql",
                "sql/**/*.sql",
            ],
        },
        "reviewers": {
            "spark-runtime-reviewer": {
                "enabled": True,
                "alias": "reviewer_deep",
                "agent_name": "spark-runtime-reviewer",
                "description": "PySpark execution plans, skew/shuffle risks, Delta Lake write semantics, notebook cell contracts.",
                "globs": ["**/*.ipynb", "**/spark/**/*.py", "notebooks/**"],
                "signals": ["stateful_logic", "concurrency", "idempotency"],
                "always_on_tier2": False,
            },
            "sql-data-reviewer": {
                "enabled": True,
                "alias": "reviewer_deep",
                "agent_name": "sql-data-reviewer",
                "description": "Table grain, primary/merge keys, Delta/SQL MERGE source uniqueness, null semantics, window determinism, DDL drift.",
                "globs": ["**/*.sql", "**/*.ipynb"],
                "signals": ["data_model_change", "idempotency", "data_evidence_required"],
                "always_on_tier2": False,
            },
            "pipeline-orchestration-reviewer": {
                "enabled": True,
                "alias": "reviewer_fast",
                "agent_name": "pipeline-orchestration-reviewer",
                "description": "DAG parameters, pre-checks, watermarking, retry/timeout propagation, ForEach concurrency.",
                "globs": ["pipelines/**/*.json", "dags/**/*.py"],
                "signals": ["retry_recovery", "partial_failure", "event_ordering"],
                "always_on_tier2": False,
            },
        },
        "verify": {
            "lanes": {
                "notebook_structure": {
                    "enabled": True,
                    "kind": "builtin_notebook",
                    "globs": ["**/*.ipynb"],
                },
                "sqlfluff_lint": {
                    "enabled": False,
                    "kind": "command",
                    "globs": ["**/*.sql"],
                    "command": ["{python}", "-X", "utf8", "-m", "sqlfluff", "lint", "{files}"],
                },
            }
        },
    },
    "ak-pack-backend-jvm": {
        "tiers": {
            "tier2_path_globs": [
                "**/db/migration/**/*.sql",
                "**/OpenApiConfig*.java",
                "**/SecurityConfig*.java",
            ],
        },
        "reviewers": {
            "api-contract-reviewer": {
                "enabled": True,
                "alias": "reviewer_fast",
                "agent_name": "api-contract-reviewer",
                "description": "REST paths, DTO JSON serialization, paging/error envelopes, OpenAPI specs vs underlying SQL/entity schema.",
                "globs": ["**/api/**/*.java", "**/controller/**/*.java", "**/dto/**/*.java", "**/entity/**/*.java", "**/*.sql"],
                "signals": ["api_contract_change", "cross_system", "data_model_change"],
                "always_on_tier2": False,
            },
            "jpa-performance-reviewer": {
                "enabled": True,
                "alias": "reviewer_deep",
                "agent_name": "jpa-performance-reviewer",
                "description": "JPA/Hibernate N+1 queries, fetch plans, Specification index coverage, read-only transactions, connection pooling.",
                "globs": ["**/repository/**/*.java", "**/service/**/*.java", "**/entity/**/*.java", "**/*.sql"],
                "signals": ["transaction_boundaries", "concurrency"],
                "always_on_tier2": False,
            },
            "app-security-reviewer": {
                "enabled": True,
                "alias": "reviewer_deep",
                "agent_name": "app-security-reviewer",
                "description": "Input validation, dynamic query/JPQL injection, auth boundaries, actuator exposure, secrets and PII logging.",
                "globs": ["**/config/**/*.java", "**/web/**/*.java", "**/application*.yml", "**/pom.xml", "**/Dockerfile*"],
                "signals": ["security_sensitive", "api_contract_change"],
                "always_on_tier2": False,
            },
        },
        "verify": {
            "lanes": {
                "java_maven": {
                    "enabled": False,
                    "kind": "command",
                    "globs": ["**/*.java", "**/pom.xml"],
                    "command": ["{mvnw}", "-q", "-B", "test"],
                },
            }
        },
    },
}


LOCALE_STRINGS: dict[str, dict[str, str]] = {
    "vi": {
        "closeout_done": "Đã làm",
        "closeout_decisions": "Quyết định hiện hành",
        "closeout_user_actions": "Bạn cần chạy / Xác nhận",
        "closeout_waiting": "Agent đang chờ",
        "closeout_learning": "Đề xuất học hỏi & Cá nhân hóa",
        "nothing_pending": "Không có bước thủ công nào cần chạy.",
        "ready_for_commit": "Sẵn sàng commit khi bạn yêu cầu.",
    },
    "en": {
        "closeout_done": "Completed",
        "closeout_decisions": "Active Decisions",
        "closeout_user_actions": "Action Required",
        "closeout_waiting": "Waiting On",
        "closeout_learning": "Learning & Personalization Proposals",
        "nothing_pending": "No manual action required.",
        "ready_for_commit": "Ready to commit upon your request.",
    },
}


def fresh_defaults() -> dict[str, Any]:
    """Return a deep copy of CORE_DEFAULTS."""
    return copy.deepcopy(CORE_DEFAULTS)
