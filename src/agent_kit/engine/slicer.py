"""Token-Surgical Context Slicer (`ak toc` and `ak show`).

Supports `.md`, `.ipynb` (Jupyter/Fabric notebooks with JSON line mapping),
`.sql` (DDL/DML/CTE blocks), `.py` (AST classes & functions), and `.java` (classes, endpoints, methods).
Eliminates full-file context bloat without needing an always-on MCP server.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path


class SlicerError(ValueError):
    """Raised when `toc` or `show` receives an unsupported file or invalid anchor."""


@dataclass(frozen=True)
class SectionSlice:
    kind: str
    name: str
    start_line: int  # 1-based inclusive
    end_line: int    # 1-based inclusive
    detail: str = ""


@dataclass(frozen=True)
class NotebookCell:
    index: int
    cell_id: str
    cell_type: str
    source: str
    json_start: int | None
    json_end: int | None


def _bound_lines(text: str, max_lines: int) -> str:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text.rstrip()
    extra = len(lines) - max_lines
    return "\n".join(lines[:max_lines]) + f"\n... [truncated {extra} lines; narrow anchor or increase --max-lines]"


def parse_markdown_sections(text: str) -> list[SectionSlice]:
    lines = text.splitlines()
    raw: list[tuple[int, str, int]] = []
    fence: str | None = None
    for lineno, line in enumerate(lines, start=1):
        fmatch = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fmatch:
            marker = fmatch.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is not None:
            continue
        hmatch = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if hmatch:
            title = re.sub(r"\s+#+\s*$", "", hmatch.group(2)).strip()
            raw.append((len(hmatch.group(1)), title, lineno))

    sections: list[SectionSlice] = []
    for idx, (level, title, start) in enumerate(raw):
        end = len(lines)
        for next_level, _, next_start in raw[idx + 1:]:
            if next_level <= level:
                end = next_start - 1
                break
        sections.append(SectionSlice("#" * level, title, start, end))
    return sections


def parse_notebook_cells(path: Path) -> list[NotebookCell]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
        doc = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SlicerError(f"{path}: invalid notebook JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise SlicerError(f"{path}: notebook root must be a JSON object.")
    raw_cells = doc.get("cells", [])
    if not isinstance(raw_cells, list):
        raise SlicerError(f"{path}: `cells` is not a list.")

    lines = raw.splitlines()
    markers = [i for i, ln in enumerate(lines, start=1) if re.match(r'^\s*"cell_type"\s*:', ln)]
    ranges: list[tuple[int | None, int | None]] = [(None, None)] * len(raw_cells)
    if len(markers) == len(raw_cells):
        mapped: list[tuple[int | None, int | None]] = []
        for idx, start in enumerate(markers):
            end = markers[idx + 1] - 2 if idx + 1 < len(markers) else len(lines)
            mapped.append((max(1, start - 1), end))
        ranges = mapped

    cells: list[NotebookCell] = []
    for idx, item in enumerate(raw_cells):
        src_val = item.get("source", [])
        src = "".join(src_val) if isinstance(src_val, list) else str(src_val)
        cells.append(
            NotebookCell(
                index=idx,
                cell_id=str(item.get("id", f"cell-{idx}")),
                cell_type=str(item.get("cell_type", "code")),
                source=src,
                json_start=ranges[idx][0],
                json_end=ranges[idx][1],
            )
        )
    return cells


def parse_python_sections(text: str) -> list[SectionSlice]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise SlicerError(f"Python syntax error at line {exc.lineno}: {exc.msg}") from exc
    sections: list[SectionSlice] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            start = getattr(node, "lineno", 1)
            end = getattr(node, "end_lineno", start)
            methods: list[str] = []
            if isinstance(node, ast.ClassDef):
                methods = [
                    n.name
                    for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
            detail = f"methods: {', '.join(methods)}" if methods else ""
            sections.append(SectionSlice(kind, node.name, start, end, detail))
    return sections


SQL_STATEMENT_RE = re.compile(
    r"^\s*(CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|INDEX|SCHEMA|FUNCTION)\s+(?:IF\s+NOT\s+EXISTS\s+)?[\w.\"`\[]+|"
    r"ALTER\s+TABLE\s+[\w.\"`\[]+|MERGE\s+INTO\s+[\w.\"`\[]+|INSERT\s+INTO\s+[\w.\"`\[]+|WITH\s+[\w\"]+\s+AS)",
    re.IGNORECASE,
)


def parse_sql_sections(text: str) -> list[SectionSlice]:
    lines = text.splitlines()
    hits: list[tuple[str, int]] = []
    for lineno, line in enumerate(lines, start=1):
        match = SQL_STATEMENT_RE.match(line)
        if match:
            label = re.sub(r"\s+", " ", match.group(1)).strip()
            hits.append((label, lineno))
    sections: list[SectionSlice] = []
    for idx, (label, start) in enumerate(hits):
        end = hits[idx + 1][1] - 1 if idx + 1 < len(hits) else len(lines)
        sections.append(SectionSlice("sql", label, start, end))
    return sections


JAVA_DECL_RE = re.compile(
    r"^\s*(?:@(?:Get|Post|Put|Delete|Patch|Request)Mapping[^\n]*|"
    r"(?:public|protected|private)\s+(?:static\s+)?(?:final\s+)?(?:class|interface|record|enum|[\w<>?,.\[\]]+)\s+(\w+)\s*[\({])"
)


def parse_java_sections(text: str) -> list[SectionSlice]:
    lines = text.splitlines()
    sections: list[SectionSlice] = []
    pending_mapping = ""
    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if re.match(r"^@(?:Get|Post|Put|Delete|Patch|Request)Mapping", stripped):
            pending_mapping = stripped
            continue
        decl = re.match(
            r"^\s*(?:public|protected|private)\s+(?:static\s+)?(?:final\s+)?(class|interface|record|enum|[\w<>?,.\[\]]+)\s+(\w+)\s*([\({])",
            line,
        )
        if decl:
            kind_tok, name, _ = decl.groups()
            kind = kind_tok if kind_tok in {"class", "interface", "record", "enum"} else "method"
            # Scan forward until opening `{` (or `;` for interface signatures) and match closing `}`
            end = lineno
            depth = 0
            saw_open_brace = False
            for scan in range(lineno - 1, len(lines)):
                opens = lines[scan].count("{")
                closes = lines[scan].count("}")
                if opens > 0:
                    saw_open_brace = True
                depth += opens - closes
                if saw_open_brace and depth <= 0:
                    end = scan + 1
                    break
                if not saw_open_brace and ";" in lines[scan]:
                    end = scan + 1
                    break
            sections.append(SectionSlice(kind, name, lineno, end, pending_mapping))
            pending_mapping = ""
    return sections


def render_toc(path: Path) -> str:
    """Return a compact table of contents for `.md`, `.ipynb`, `.py`, `.sql`, or `.java`."""
    if not path.is_file():
        raise SlicerError(f"File not found: {path}")
    suffix = path.suffix.lower()

    if suffix == ".ipynb":
        out: list[str] = []
        for cell in parse_notebook_cells(path):
            jrange = f"L{cell.json_start}-L{cell.json_end}" if cell.json_start else "json:?"
            src_lines = cell.source.splitlines()
            first = next((ln.strip()[:72] for ln in src_lines if ln.strip()), "<empty>")
            defs = re.findall(r"^\s*(?:def|class)\s+(\w+)", cell.source, re.MULTILINE)
            defs_txt = f" | defs: {','.join(defs)}" if defs else ""
            out.append(
                f"[{cell.index}] {cell.cell_type} id={cell.cell_id} ({jrange}, {len(src_lines)} lines) | {first}{defs_txt}"
            )
        return "\n".join(out)

    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if suffix == ".md":
        secs = parse_markdown_sections(text)
    elif suffix == ".py":
        secs = parse_python_sections(text)
    elif suffix == ".sql":
        secs = parse_sql_sections(text)
    elif suffix == ".java":
        secs = parse_java_sections(text)
    else:
        raise SlicerError(
            f"Unsupported extension {suffix!r}. Supported: .md, .ipynb, .py, .sql, .java"
        )

    if not secs:
        total = len(text.splitlines())
        return f"(no structural anchors detected; {total} lines total — use L1-L{min(total, 100)})"

    return "\n".join(
        f"{s.kind} {s.name} | L{s.start_line}-L{s.end_line}"
        + (f" | {s.detail}" if s.detail else "")
        for s in secs
    )


def render_show(path: Path, anchor: str, max_lines: int = 250) -> str:
    """Extract a specific anchor (`L10-L50`, heading/symbol prefix, `cell:0-2`, `id:...`, `def:...`, `grep:...`)."""
    if not path.is_file():
        raise SlicerError(f"File not found: {path}")
    if max_lines < 1:
        raise SlicerError("--max-lines must be >= 1")

    suffix = path.suffix.lower()
    if suffix == ".ipynb":
        cells = parse_notebook_cells(path)
        selected: list[NotebookCell] = []
        if m := re.fullmatch(r"cell:(\d+)(?:-(\d+))?", anchor, re.IGNORECASE):
            start = int(m.group(1))
            end = int(m.group(2) or start)
            if start < 0 or end < start or end >= len(cells):
                raise SlicerError(f"Cell range {anchor!r} out of bounds (0..{len(cells) - 1}).")
            selected = cells[start : end + 1]
        elif anchor.lower().startswith("id:"):
            cid = anchor[3:]
            selected = [c for c in cells if c.cell_id == cid]
        elif anchor.lower().startswith("def:"):
            sym = anchor[4:]
            selected = [
                c
                for c in cells
                if re.search(rf"^\s*(?:def|class)\s+{re.escape(sym)}\b", c.source, re.MULTILINE)
            ]
        elif anchor.lower().startswith("grep:"):
            try:
                pat = re.compile(anchor[5:], re.IGNORECASE)
            except re.error as exc:
                raise SlicerError(f"Invalid grep regex {anchor[5:]!r}: {exc}") from exc
            hits: list[str] = []
            for c in cells:
                for lno, ln in enumerate(c.source.splitlines(), start=1):
                    if pat.search(ln):
                        hits.append(f"[cell {c.index} L{lno}] {ln}")
            return _bound_lines("\n".join(hits) if hits else "no matches", max_lines)
        else:
            raise SlicerError(
                f"Unsupported notebook anchor {anchor!r}. Use cell:N[-M], id:<id>, def:<name>, or grep:<regex>."
            )
        if not selected:
            raise SlicerError(f"No notebook cell matched {anchor!r}.")
        rendered = "\n\n".join(
            f"# --- cell {c.index} id={c.cell_id} type={c.cell_type} json=L{c.json_start}-L{c.json_end} ---\n{c.source.rstrip()}"
            for c in selected
        )
        return _bound_lines(rendered, max_lines)

    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()

    if m := re.fullmatch(r"L(\d+)-L(\d+)", anchor, re.IGNORECASE):
        start, end = int(m.group(1)), int(m.group(2))
        if start < 1 or end < start or end > len(lines):
            raise SlicerError(f"Invalid line range {anchor!r} (file has {len(lines)} lines).")
        return _bound_lines("\n".join(lines[start - 1 : end]), max_lines)

    if anchor.lower().startswith("grep:"):
        try:
            pat = re.compile(anchor[5:], re.IGNORECASE)
        except re.error as exc:
            raise SlicerError(f"Invalid grep regex {anchor[5:]!r}: {exc}") from exc
        hits = [f"L{idx}: {ln}" for idx, ln in enumerate(lines, start=1) if pat.search(ln)]
        return _bound_lines("\n".join(hits) if hits else "no matches", max_lines)

    if suffix == ".md":
        secs = parse_markdown_sections(text)
    elif suffix == ".py":
        secs = parse_python_sections(text)
    elif suffix == ".sql":
        secs = parse_sql_sections(text)
    elif suffix == ".java":
        secs = parse_java_sections(text)
    else:
        raise SlicerError(f"Unsupported extension {suffix!r} for named anchor lookup.")

    matches = [s for s in secs if s.name.casefold().startswith(anchor.casefold())]
    if not matches:
        matches = [s for s in secs if anchor.casefold() in s.name.casefold()]
    if not matches:
        raise SlicerError(f"Anchor {anchor!r} not found in {path.name}.")
    target = matches[0]
    return _bound_lines("\n".join(lines[target.start_line - 1 : target.end_line]), max_lines)
