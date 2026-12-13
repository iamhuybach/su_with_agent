---
name: backend-runtime-smoke
description: >-
  Use this skill to verify Spring Boot + PostgreSQL changes locally with Maven/Testcontainers
  and execute read-only Docker/Postgres health & schema probes.
---

# Backend Local Verification & Smoke Probe

1. Execute configured deterministic verification (`ak verify`, including Maven + Testcontainers when enabled):
```powershell
python -m agent_kit verify --task <task-id>
```
   *(Never treat `--diagnostic` / skipped Docker runs as a passing gate!)*

2. When local Docker Compose is running, inspect container health and read-only Postgres schema automatically:
```powershell
python -m agent_kit probe docker_local --id p_containers --query "ps" --task <task-id>
python -m agent_kit probe postgres_local --id p_tables --query "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')" --task <task-id>
```
