# Backend JVM & Relational DB Invariants (Spring Boot, JPA, PostgreSQL)

## 1. Schema & API Contract Alignment
- PostgreSQL DDL, JPA `@Entity` / `@IdClass` mappings, DTO JSON field names, and OpenAPI annotations must stay **100% synchronized**. Never silently drop or rename response fields without recording an explicit API contract decision in `task.yaml`.
- Enforce mandatory upper-bounded pagination on collection endpoints; never expose unbounded `findAll()` queries over HTTP.

## 2. Transaction & Query Performance
- Annotate read endpoints/service methods with `@Transactional(readOnly = true)`.
- Prevent Hibernate N+1 queries via explicit projections, `@EntityGraph`, or `JOIN FETCH`, and verify every dynamic `Specification` / filter predicate is backed by a composite or partial PostgreSQL index.

## 3. Configuration & Security Hygiene
- Never hardcode environment gateway URLs, database hosts, or credentials in Java source, `application*.yml`, or OpenAPI configs; inject strictly through `${ENV_VAR:}` placeholders.
- Integration tests must verify real PostgreSQL behavior (e.g. via Testcontainers) rather than mocking away SQL/JPA semantics.
