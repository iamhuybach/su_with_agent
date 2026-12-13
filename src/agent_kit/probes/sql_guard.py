"""Strict Single-Pass Lexer SQL Firewall, Row-Cap Enforcer, and PII Redactor for Evidence Probes."""

from __future__ import annotations

import re
from typing import Any

FORBIDDEN_SQL_VERBS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|"
    r"EXEC|EXECUTE|CALL|VACUUM|COPY|INTO\s+OUTFILE|ATTACH|DETACH|COMMIT|ROLLBACK|"
    r"PG_READ_FILE|PG_READ_BINARY_FILE|PG_LS_DIR|LO_IMPORT|LO_EXPORT|LO_UNLINK|"
    r"DBLINK|DBLINK_EXEC|PG_TERMINATE_BACKEND|PG_CANCEL_BACKEND|SET_CONFIG|"
    r"OPENROWSET|OPENDATASOURCE|OPENQUERY|PRAGMA\s+\w+\s*=)\b",
    re.IGNORECASE,
)

SELECT_INTO_RE = re.compile(r"\bINTO\s+[A-Za-z_\"\[\]#]", re.IGNORECASE)

ALLOWED_SQL_STARTS = re.compile(
    r"^\s*(SELECT|WITH|EXPLAIN|SHOW|DESCRIBE|DESC)\b",
    re.IGNORECASE,
)

PROBE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
DSN_CRED_RE = re.compile(r"(://[^:/\s@]+:)([^@\s]+)(@)")
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:0?\d{2,3}[\s.-]?\d{3}[\s.-]?\d{4}|\d{12})(?!\w)")
SECRET_KEY_RE = re.compile(
    r"(password|passwd|pwd|secret|token|api_key|apikey|private_key|client_secret|authorization|cookie)",
    re.IGNORECASE,
)


class SqlFirewallError(ValueError):
    """Raised when a probe SQL query or probe_id violates read-only safety invariants."""


def validate_probe_id(probe_id: str) -> str:
    if not PROBE_ID_RE.fullmatch(probe_id):
        raise SqlFirewallError(
            f"Invalid probe_id {probe_id!r}. Allowed: alphanumeric, '.', '_', '-' (max 64 chars)."
        )
    return probe_id


def strip_sql_comments_and_strings(sql: str) -> str:
    """Single-pass lexical scanner neutralizing comments and string/identifier literals without quote desync."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        # Reject PostgreSQL dollar-quoted strings (`$$...$$` or `$tag$...$tag$`) outright in read-only probes
        if ch == "$" and (nxt == "$" or nxt.isalpha() or nxt == "_"):
            m = re.match(r"^\$[A-Za-z0-9_]*\$", sql[i:])
            if m:
                raise SqlFirewallError("Dollar-quoted strings are prohibited in read-only SQL probes.")

        # Line comment `-- ...`
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # Nested block comment `/* ... */`
        if ch == "/" and nxt == "*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if i + 1 < n and sql[i] == "/" and sql[i + 1] == "*":
                    depth += 1
                    i += 2
                elif i + 1 < n and sql[i] == "*" and sql[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth != 0:
                raise SqlFirewallError("Unclosed /* block comment in SQL probe.")
            out.append(" ")
            continue

        # Single-quoted string literal `'...'` (supporting `''` and `\'`)
        if ch == "'":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "\\":
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise SqlFirewallError("Unclosed single-quoted string literal in SQL probe.")
            out.append("''")
            continue

        # Double-quoted identifier `"..."`
        if ch == '"':
            i += 1
            closed = False
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise SqlFirewallError("Unclosed double-quoted identifier in SQL probe.")
            out.append('"ident"')
            continue

        # Bracketed T-SQL identifier `[...]`
        if ch == "[":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "]":
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise SqlFirewallError("Unclosed bracketed identifier in SQL probe.")
            out.append("[ident]")
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def validate_readonly_sql(sql: str) -> str:
    """Verify that `sql` is a single read-only statement with zero table-creating or admin side effects."""
    trimmed = sql.strip()
    if not trimmed:
        raise SqlFirewallError("SQL query cannot be empty.")

    skeleton = strip_sql_comments_and_strings(trimmed).strip()
    if skeleton.endswith(";"):
        skeleton = skeleton[:-1].strip()
        trimmed = trimmed.rstrip().rstrip(";").rstrip()

    if ";" in skeleton:
        raise SqlFirewallError("Multi-statement SQL probes are prohibited.")

    if not ALLOWED_SQL_STARTS.match(skeleton):
        raise SqlFirewallError(
            "Probe SQL must begin with SELECT, WITH, EXPLAIN, SHOW, or DESCRIBE."
        )

    forbidden = FORBIDDEN_SQL_VERBS.search(skeleton)
    if forbidden:
        raise SqlFirewallError(
            f"Forbidden mutating/admin SQL keyword detected in probe: {forbidden.group(1).upper()}"
        )

    if SELECT_INTO_RE.search(skeleton):
        raise SqlFirewallError("`SELECT ... INTO` table creation is prohibited in read-only probes.")

    return trimmed


def enforce_row_limit(sql: str, max_rows: int = 50, dialect: str = "ansi") -> str:
    """Guarantee an unbypassable upper row cap on SELECT/WITH queries."""
    if max_rows < 1:
        raise SqlFirewallError("max_rows must be >= 1")
    checked = validate_readonly_sql(sql)
    skeleton = strip_sql_comments_and_strings(checked).strip()
    if not re.match(r"^(SELECT|WITH)\b", skeleton, re.IGNORECASE):
        return checked

    if dialect == "tsql":
        # Clamp existing TOP (N) if higher than max_rows
        def _clamp_top(m: re.Match[str]) -> str:
            val = int(m.group(2))
            return f"{m.group(1)} ({min(val, max_rows)})"

        if re.search(r"\bTOP\s*\(?\s*\d+\s*\)?", skeleton, re.IGNORECASE):
            return re.sub(
                r"\b(TOP)\s*\(?\s*(\d+)\s*\)?",
                _clamp_top,
                checked,
                flags=re.IGNORECASE,
            )
        if re.match(r"^SELECT\s+DISTINCT\b", skeleton, re.IGNORECASE):
            return re.sub(
                r"(?i)\bSELECT\s+DISTINCT\b",
                f"SELECT DISTINCT TOP ({max_rows})",
                checked,
                count=1,
            )
        if re.match(r"^SELECT\b", skeleton, re.IGNORECASE):
            return re.sub(
                r"(?i)\bSELECT\b",
                f"SELECT TOP ({max_rows})",
                checked,
                count=1,
            )
        return checked

    # ANSI / Postgres / SparkSQL: clamp any trailing `LIMIT N` > max_rows, or append outer `LIMIT max_rows`
    tail_limit = re.search(r"\bLIMIT\s+(\d+)\s*$", skeleton, re.IGNORECASE)
    if tail_limit:
        n_val = int(tail_limit.group(1))
        if n_val <= max_rows:
            return checked
        return re.sub(r"(?i)\bLIMIT\s+\d+\s*$", f"LIMIT {max_rows}", checked)
    return f"{checked}\nLIMIT {max_rows}"


def redact_text(value: str) -> str:
    value = DSN_CRED_RE.sub(r"\1[REDACTED_SECRET]\3", value)
    value = EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    value = BEARER_RE.sub("Bearer [REDACTED_TOKEN]", value)
    value = JWT_RE.sub("[REDACTED_JWT]", value)
    value = PHONE_RE.sub("[REDACTED_PII_NUM]", value)
    return value


def redact_payload(obj: Any) -> Any:
    """Recursively redact PII, DSN passwords, JWTs, and tokens before persisting probe evidence."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, list):
        return [redact_payload(x) for x in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if SECRET_KEY_RE.search(str(k)):
                out[k] = "[REDACTED_SECRET]"
            else:
                out[k] = redact_payload(v)
        return out
    return obj
