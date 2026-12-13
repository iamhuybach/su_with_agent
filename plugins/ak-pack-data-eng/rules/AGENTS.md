# Data Engineering Pack Invariants (Medallion, Spark & Delta Lake)

## 1. Medallion Layer Separation
- **Bronze**: Raw append/CDC capture with immutable ingestion metadata. Never apply destructive business filtering in Bronze.
- **Silver**: Canonical entity resolution, deduplication, deterministic surrogate/hash keys, and shared business normalization.
- **Gold**: Serving projections and domain-specific aggregations. Gold tables must read from Silver (or approved reference dims), never chain Gold-to-Gold dependencies unless explicitly justified in `spec.md`.

## 2. Explicit Grain, Keys & Deterministic MERGE
- Every table transformation must declare its exact **grain** (primary/natural key columns) before writing SQL or PySpark.
- Every `MERGE INTO` source dataset must be **provably unique** on the merge match key (`QUALIFY ROW_NUMBER() OVER (...) = 1` or deterministic aggregation) so Spark/Delta never throws non-deterministic multi-match runtime errors.
- Rerunning any batch window with identical inputs must be **idempotent** (zero row duplication, deterministic timestamps/hashes, safe watermark advancement only after target commit).

## 3. Notebook & Capacity Hygiene
- Use `ak toc <notebook.ipynb>` and `ak show <notebook.ipynb> cell:N` to inspect and edit specific cells without corrupting surrounding JSON structure or clearing required Fabric/Databricks metadata.
- Avoid `collect()` / `toPandas()` on unbounded DataFrames, unpartitioned full-table scans on incremental tables, and cartesian joins.
