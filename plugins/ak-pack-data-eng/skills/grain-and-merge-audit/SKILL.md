---
name: grain-and-merge-audit
description: >-
  Use this skill before finalizing any Tier 2 data model change or Delta/SQL MERGE transformation
  to prove key uniqueness, deterministic tie-breaking, and null-safe change detection.
---

# Grain & Idempotent MERGE Audit Checklist

1. **Declare Grain**: Write the exact natural/surrogate primary key tuple `(k1, k2, ...)`.
2. **Prove Source Uniqueness**: Ensure the `USING` subquery deduplicates on `(k1, k2, ...)` with a total deterministic ordering (include primary key or content hash as final tie-breaker).
3. **Null-Safe Change Predicate**: In `WHEN MATCHED AND (...)`, use `NOT (t.col <=> s.col)` (Spark SQL) or `t.col IS DISTINCT FROM s.col` (PostgreSQL) so `NULL -> value` and `value -> NULL` updates are never silently dropped.
4. **Rerun Invariant**: Confirm running the exact same batch twice produces `0` updated/inserted rows on the second run (excluding explicit audit heartbeat columns if separated).
