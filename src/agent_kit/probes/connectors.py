"""Hybrid Read-Only Evidence Probe Connectors.

- `postgres`: 100% automated read-only SQL execution via `psycopg` or `psql`.
- `fabric_sql`: Hybrid Microsoft Fabric SQL Analytics Endpoint connector:
    1. Attempts Entra ID token acquisition (`az account get-access-token`) + `pyodbc` read-only query.
    2. Automatically falls back (`fallback_mode: script`) to generating ready-to-run Fabric SQL + PySpark
       probe artifacts under `.ai/tasks/<task-id>/evidence/probes/` when VPN/auth/driver is unavailable.
- `docker` / `git`: Automated read-only local container and repository state introspection.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_kit.config.loader import LoadedConfig
from agent_kit.probes.sql_guard import (
    SqlFirewallError,
    enforce_row_limit,
    redact_payload,
    redact_text,
    validate_probe_id,
)


@dataclass(frozen=True)
class ProbeResult:
    probe_id: str
    source: str
    status: str  # "EXECUTED", "FALLBACK_SCRIPT_GENERATED", "ERROR"
    row_count: int
    artifact_path: Path
    message: str


def _persist_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sanitized = redact_payload(payload)
    path.write_text(json.dumps(sanitized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def run_postgres_probe(
    *,
    probe_id: str,
    sql: str,
    dsn_env: str,
    evidence_dir: Path,
    max_rows: int = 50,
    environment: dict[str, str] | None = None,
) -> ProbeResult:
    """Execute a read-only PostgreSQL probe using `psycopg` or `psql`."""
    validate_probe_id(probe_id)
    env = os.environ if environment is None else environment
    bounded_sql = enforce_row_limit(sql, max_rows=max_rows, dialect="ansi")
    dsn = env.get(dsn_env, "").strip()
    out_file = evidence_dir / "results" / f"{probe_id}.json"

    if not dsn:
        _persist_json(
            out_file,
            {
                "probe_id": probe_id,
                "status": "ERROR",
                "error": f"Environment variable {dsn_env!r} is not set.",
                "query": bounded_sql,
            },
        )
        return ProbeResult(probe_id, "postgres", "ERROR", 0, out_file, f"Missing env var {dsn_env}")

    # Attempt 1: psycopg v3 in strict read_only mode
    try:
        import psycopg  # type: ignore[import-not-found]

        with psycopg.connect(dsn, connect_timeout=10) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(bounded_sql)
                cols = [desc[0] for desc in (cur.description or [])]
                raw_rows = cur.fetchmany(max_rows)
                rows = [dict(zip(cols, [str(v) if v is not None else None for v in r], strict=False)) for r in raw_rows]
        _persist_json(
            out_file,
            {
                "probe_id": probe_id,
                "source": "postgres:psycopg",
                "executed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "query": bounded_sql,
                "row_count": len(rows),
                "rows": rows,
            },
        )
        return ProbeResult(probe_id, "postgres", "EXECUTED", len(rows), out_file, f"Fetched {len(rows)} row(s)")
    except ImportError:
        pass
    except Exception as exc:
        _persist_json(
            out_file,
            {"probe_id": probe_id, "status": "ERROR", "query": bounded_sql, "error": str(exc)},
        )
        return ProbeResult(probe_id, "postgres", "ERROR", 0, out_file, f"Postgres error: {exc}")

    # Attempt 2: psql CLI in read-only transaction wrapper (passes DSN via env var, never CLI argv)
    psql_env = dict(os.environ)
    psql_env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    proc = subprocess.run(
        ["psql", f"--dbname={dsn}", "-v", "ON_ERROR_STOP=1", "--csv", "-c", bounded_sql],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=psql_env,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        err = redact_text(proc.stderr.strip() or proc.stdout.strip())
        _persist_json(out_file, {"probe_id": probe_id, "status": "ERROR", "query": bounded_sql, "error": err})
        return ProbeResult(probe_id, "postgres", "ERROR", 0, out_file, f"psql failed: {err[:160]}")

    reader = csv.DictReader(io.StringIO(proc.stdout))
    csv_rows = [dict(r) for _, r in zip(range(max_rows), reader, strict=False)]
    _persist_json(
        out_file,
        {
            "probe_id": probe_id,
            "source": "postgres:psql",
            "executed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "query": bounded_sql,
            "row_count": len(csv_rows),
            "rows": csv_rows,
        },
    )
    return ProbeResult(probe_id, "postgres", "EXECUTED", len(csv_rows), out_file, f"Fetched {len(csv_rows)} row(s) via psql")


def _write_fabric_fallback_scripts(
    probe_id: str,
    bounded_tsql: str,
    original_sql: str,
    evidence_dir: Path,
    reason: str,
    max_rows: int,
) -> ProbeResult:
    """Generate copy-pasteable Fabric SQL & PySpark notebook probe files when live network/auth is offline."""
    probes_dir = evidence_dir / "probes"
    probes_dir.mkdir(parents=True, exist_ok=True)
    sql_path = probes_dir / f"{probe_id}.fabric.sql"
    py_path = probes_dir / f"{probe_id}.pyspark.py"
    spark_sql = enforce_row_limit(original_sql, max_rows=max_rows, dialect="ansi")

    safe_reason = redact_text(reason)
    sql_path.write_text(
        f"-- Probe ID: {probe_id}\n"
        f"-- Fallback reason: {safe_reason}\n"
        f"-- Paste into Lakehouse SQL Analytics Endpoint (Read-Only, max {max_rows} rows):\n\n"
        f"{bounded_tsql};\n",
        encoding="utf-8",
    )
    py_path.write_text(
        f"# Probe ID: {probe_id} (PySpark Read-Only Fallback)\n"
        f"# Save JSON output into: {(evidence_dir / 'results' / (probe_id + '.json')).as_posix()}\n"
        f"import json\n"
        f"df = spark.sql({spark_sql!r}).limit({max_rows})\n"
        f"rows = [json.loads(r) for r in df.toJSON().collect()]\n"
        f"print(json.dumps({{'probe_id': {probe_id!r}, 'row_count': len(rows), 'rows': rows}}, indent=2, ensure_ascii=False))\n",
        encoding="utf-8",
    )
    return ProbeResult(
        probe_id=probe_id,
        source="fabric_sql",
        status="FALLBACK_SCRIPT_GENERATED",
        row_count=0,
        artifact_path=py_path,
        message=f"Live Fabric SQL unavailable ({reason}); generated {sql_path.name} and {py_path.name}.",
    )


def run_fabric_sql_probe(
    *,
    probe_id: str,
    sql: str,
    endpoint_env: str,
    database_env: str,
    evidence_dir: Path,
    max_rows: int = 50,
    fallback_mode: str = "script",
    environment: dict[str, str] | None = None,
) -> ProbeResult:
    """Hybrid Microsoft Fabric SQL Analytics Endpoint read-only probe with Entra ID + graceful offline fallback."""
    validate_probe_id(probe_id)
    env = os.environ if environment is None else environment
    bounded_tsql = enforce_row_limit(sql, max_rows=max_rows, dialect="tsql")
    endpoint = env.get(endpoint_env, "").strip()
    database = env.get(database_env, "").strip()
    if re.search(r"[;{}]", endpoint) or re.search(r"[;{}]", database):
        raise SqlFirewallError("Invalid characters in Fabric endpoint or database environment variable.")
    out_file = evidence_dir / "results" / f"{probe_id}.json"

    if not endpoint or not database:
        reason = f"env {endpoint_env} or {database_env} not set"
        if fallback_mode == "script":
            return _write_fabric_fallback_scripts(probe_id, bounded_tsql, sql, evidence_dir, reason, max_rows)
        return ProbeResult(probe_id, "fabric_sql", "ERROR", 0, out_file, reason)

    try:
        import pyodbc  # type: ignore[import-not-found]
    except ImportError:
        reason = "pyodbc package not installed"
        if fallback_mode == "script":
            return _write_fabric_fallback_scripts(probe_id, bounded_tsql, sql, evidence_dir, reason, max_rows)
        return ProbeResult(probe_id, "fabric_sql", "ERROR", 0, out_file, reason)

    try:
        tok_proc = subprocess.run(
            [
                "az",
                "account",
                "get-access-token",
                "--resource",
                "https://database.windows.net",
                "--query",
                "accessToken",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        token = tok_proc.stdout.strip()
        if tok_proc.returncode != 0 or not token:
            raise RuntimeError(tok_proc.stderr.strip() or "az login token unavailable")

        token_bytes = token.encode("utf-16-le")
        token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)
        conn_str = (
            "Driver={ODBC Driver 18 for SQL Server};"
            f"Server={endpoint},1433;"
            f"Database={database};"
            "Encrypt=yes;TrustServerCertificate=no;ApplicationIntent=ReadOnly;Connection Timeout=15;"
        )
        # SQL_COPT_SS_ACCESS_TOKEN = 1256
        with pyodbc.connect(conn_str, attrs_before={1256: token_struct}) as conn:
            cur = conn.cursor()
            cur.execute(bounded_tsql)
            cols = [col[0] for col in (cur.description or [])]
            fetched = cur.fetchmany(max_rows)
            rows = [
                dict(zip(cols, [str(v) if v is not None else None for v in row], strict=False))
                for row in fetched
            ]
        _persist_json(
            out_file,
            {
                "probe_id": probe_id,
                "source": "fabric_sql:live_endpoint",
                "executed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "query": bounded_tsql,
                "row_count": len(rows),
                "rows": rows,
            },
        )
        return ProbeResult(
            probe_id,
            "fabric_sql",
            "EXECUTED",
            len(rows),
            out_file,
            f"Fetched {len(rows)} row(s) directly from Fabric SQL Analytics Endpoint",
        )
    except Exception as exc:
        reason = str(exc)[:180]
        if fallback_mode == "script":
            return _write_fabric_fallback_scripts(probe_id, bounded_tsql, sql, evidence_dir, reason, max_rows)
        _persist_json(out_file, {"probe_id": probe_id, "status": "ERROR", "error": reason})
        return ProbeResult(probe_id, "fabric_sql", "ERROR", 0, out_file, reason)


def run_probe_from_config(
    config: LoadedConfig,
    *,
    source_name: str,
    probe_id: str,
    query_or_target: str,
    evidence_dir: Path,
    environment: dict[str, str] | None = None,
) -> ProbeResult:
    """Dispatch an evidence probe to a configured source (`postgres`, `fabric_sql`, `docker`, `git`)."""
    validate_probe_id(probe_id)
    probes_cfg = config.data.get("probes", {})
    max_rows = int(probes_cfg.get("max_rows", 50))
    sources: dict[str, Any] = probes_cfg.get("sources", {})
    if source_name not in sources:
        raise ValueError(f"Unknown probe source {source_name!r}. Configured: {sorted(sources)}")

    spec = sources[source_name]
    kind = spec["kind"]
    if kind == "postgres":
        return run_postgres_probe(
            probe_id=probe_id,
            sql=query_or_target,
            dsn_env=str(spec.get("dsn_env", "AK_POSTGRES_READONLY_URL")),
            evidence_dir=evidence_dir,
            max_rows=max_rows,
            environment=environment,
        )
    if kind == "fabric_sql":
        return run_fabric_sql_probe(
            probe_id=probe_id,
            sql=query_or_target,
            endpoint_env=str(spec.get("endpoint_env", "AK_FABRIC_SQL_ENDPOINT")),
            database_env=str(spec.get("database_env", "AK_FABRIC_DATABASE")),
            evidence_dir=evidence_dir,
            max_rows=max_rows,
            fallback_mode=str(spec.get("fallback_mode", "script")),
            environment=environment,
        )
    if kind == "docker":
        out_file = evidence_dir / "results" / f"{probe_id}.json"
        proc = subprocess.run(
            ["docker", "ps", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        containers = [
            json.loads(line)
            for line in proc.stdout.splitlines()
            if line.strip().startswith("{")
        ]
        _persist_json(
            out_file,
            {"probe_id": probe_id, "source": "docker", "rc": proc.returncode, "containers": containers},
        )
        status = "EXECUTED" if proc.returncode == 0 else "ERROR"
        return ProbeResult(probe_id, "docker", status, len(containers), out_file, f"Found {len(containers)} running container(s)")

    if kind == "git":
        out_file = evidence_dir / "results" / f"{probe_id}.json"
        proc = subprocess.run(
            ["git", "log", "-n", "10", "--oneline", "--", query_or_target],
            cwd=config.repo_root,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        commits = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        _persist_json(out_file, {"probe_id": probe_id, "source": "git", "target": query_or_target, "commits": commits})
        return ProbeResult(probe_id, "git", "EXECUTED", len(commits), out_file, f"Captured {len(commits)} recent commit(s)")

    raise ValueError(f"Unsupported probe kind {kind!r}")
