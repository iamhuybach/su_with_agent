---
name: openapi-ddl-drift-check
description: >-
  Use this skill when modifying PostgreSQL DDL, JPA Entities, or REST DTOs to slice and cross-check
  column types, primary keys, and exposed JSON fields across all three layers.
---

# Cross-Layer DDL <-> JPA Entity <-> DTO Drift Audit

1. Slice PostgreSQL `CREATE TABLE` definitions using `python -m agent_kit toc path/to/schema.sql` and `show`.
2. Slice corresponding `@Entity` classes (`@Table`, `@Id`, `@IdClass`, `@Column`) and verify every column name, nullability, and key matches DDL.
3. Slice response DTOs and controller `@GetMapping`/`@PostMapping` methods via `python -m agent_kit toc` to ensure JSON serialization names and OpenAPI schemas reflect the contract.
