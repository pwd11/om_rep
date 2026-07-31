"""SQL-file parser that wraps OpenMetadata's ``LineageParser``.

When the OM parser cannot extract column-level lineage (common with complex
CTEs), a regex-based fallback traces ``alias.column`` references through
CTE definitions back to originating source tables.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from metadata.ingestion.lineage.parser import LineageParser
from metadata.ingestion.lineage.models import Dialect

from om_lineage.models import ColumnEdge, ParseResult


# Lines removed before parsing so the SQL parser only sees query bodies.
_SET_RE = re.compile(r"^\s*SET\s+.+$", re.IGNORECASE)

# ── regex patterns ──────────────────────────────────────────────────────────

# "name AS (" — start of a CTE definition
_CTE_NAME_RE = re.compile(r"(?:^|\n)\s*(\w+)\s+as\s*\(", re.IGNORECASE)

# Qualified column reference:  alias.column_name
_QUALIFIED_COL_RE = re.compile(r"(\w+)\.(\w+)", re.IGNORECASE)

# FROM / JOIN schema.table [AS] alias
_FROM_TABLE_RE = re.compile(
    r"(?:FROM|JOIN)\s+(\S+)\s+(?:as\s+)?(\w+)", re.IGNORECASE,
)

# SELECT ... FROM  block
_SELECT_BLOCK_RE = re.compile(
    r"\bSELECT\b\s+(.+?)\s+\bFROM\b", re.IGNORECASE | re.DOTALL,
)

# Column alias in SELECT:  expr [AS] alias
_COL_ALIAS_RE = re.compile(
    r"(?:^|,)\s*(.+?)(?:\s+[aA][sS]\s+(\w+))?\s*(?=,|$|\bFROM\b)", re.IGNORECASE,
)


def _hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()[:12]


def _strip_set_lines(sql: str) -> tuple[str, str]:
    """Return (cleaned_sql, original_sql)."""
    lines = sql.splitlines()
    kept = [line for line in lines if not _SET_RE.match(line)]
    return "\n".join(kept), sql


# ── primary parser ──────────────────────────────────────────────────────────

def parse_sql(sql: str) -> ParseResult:
    """Parse a raw SQL string and extract table/column lineage."""
    try:
        cleaned, original = _strip_set_lines(sql)
        parser = LineageParser(cleaned, dialect=Dialect.HIVE)

        source_tables: list[str] = [str(t) for t in parser.source_tables]
        target_tables: list[str] = [str(t) for t in parser.target_tables]

        column_lineage: list[ColumnEdge] = []
        for src, tgt in parser.column_lineage:
            column_lineage.append(ColumnEdge(
                source_column=str(src), target_column=str(tgt),
            ))

        # Fallback: if the OM parser got table-level edges but missed columns,
        # try regex-based column tracing through CTEs.
        if not column_lineage and source_tables and target_tables:
            column_lineage = _cte_column_fallback(cleaned, source_tables, target_tables)

        return ParseResult(
            owner="", hash=_hash(original), parse_success=True,
            source_tables=source_tables, target_tables=target_tables,
            column_lineage=column_lineage, sql=original,
        )
    except Exception as exc:
        return ParseResult(
            owner="", hash=_hash(sql), parse_success=False,
            sql=sql, error=str(exc),
        )


# ── CTE-aware column lineage fallback ───────────────────────────────────────

def _cte_column_fallback(
    sql: str,
    source_tables: list[str],
    target_tables: list[str],
) -> list[ColumnEdge]:
    """
    Recover column-level lineage by tracing ``alias.column`` references
    through CTE definitions back to the originating source tables.

    Strategy
    --------
    1. Split CTEs: extract (name, body) for each ``name AS (...)``.
    2. For each CTE body, build:
       - *alias_map*: ``{alias: table_name}`` from FROM / JOIN clauses
       - *expr_map*: ``{column_name: expression}`` from the SELECT list
    3. For the tail (INSERT ... SELECT ... FROM ...), build the same maps.
    4. For every ``alias.column`` in the tail's SELECT, recursively trace
       through the CTE chain until we reach a physical source table.
    """
    ctes = _split_ctes(sql)
    tail = _tail_after_ctes(sql, ctes)

    target_fqn = target_tables[0] if target_tables else ""

    # ── per-CTE maps ──────────────────────────────────────────────────
    cte_alias_maps: dict[str, dict[str, str]] = {}   # cte_name -> {alias: table}
    cte_expr_maps: dict[str, dict[str, str]] = {}     # cte_name -> {col: expression}

    for cte_name, cte_body in ctes:
        cte_alias_maps[cte_name] = _build_alias_map(cte_body)
        cte_expr_maps[cte_name] = _build_select_expr_map(cte_body)

    # ── tail maps ─────────────────────────────────────────────────────
    tail_alias_map = _build_alias_map(tail)
    tail_exprs = _extract_select_exprs(tail)

    # ── trace each qualified column reference ─────────────────────────
    results: list[ColumnEdge] = []
    seen: set[tuple[str, str]] = set()

    for alias, col in _extract_qualified_cols(tail):
        source_fqn = _trace_source(
            alias, col, tail_alias_map, tail_exprs,
            cte_alias_maps, cte_expr_maps,
        )
        if source_fqn is None:
            continue
        target = f"{target_fqn}.{col}" if target_fqn else f"{alias}.{col}"
        pair = (source_fqn, target)
        if pair not in seen:
            seen.add(pair)
            results.append(ColumnEdge(source_column=source_fqn,
                                       target_column=target))

    return results


# ── CTE splitting ───────────────────────────────────────────────────────────

def _split_ctes(sql: str) -> list[tuple[str, str]]:
    """Extract CTE definitions as (name, body) pairs using bracket-counting."""
    ctes: list[tuple[str, str]] = []
    with_match = re.search(r'\bWITH\b\s+', sql, re.IGNORECASE)
    if not with_match:
        return ctes

    remainder = sql[with_match.end():]

    while True:
        name_match = _CTE_NAME_RE.search(remainder)
        if not name_match:
            break
        name = name_match.group(1)
        pos = name_match.end()  # just past the opening '('
        depth, i = 1, pos
        while i < len(remainder) and depth > 0:
            ch = remainder[i]
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            i += 1
        if depth != 0:
            break
        body = remainder[pos:i - 1].strip()
        ctes.append((name, body))
        remainder = remainder[i:]

    return ctes


def _tail_after_ctes(sql: str, ctes: list[tuple[str, str]]) -> str:
    """Return the part of the query after all CTE definitions."""
    if not ctes:
        return sql
    last_name = ctes[-1][0]
    pattern = re.compile(
        r"\b" + re.escape(last_name) + r"\s+as\s*\(", re.IGNORECASE,
    )
    match = pattern.search(sql)
    if not match:
        return sql
    pos, depth, i = match.end(), 1, match.end()
    while i < len(sql) and depth > 0:
        ch = sql[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        i += 1
    return sql[i:].strip().rstrip(";")


# ── alias / expression map builders ─────────────────────────────────────────

_SQL_KEYWORDS = {
    "select", "from", "where", "on", "and", "or", "not", "in", "is",
    "null", "true", "false", "like", "between", "case", "when", "then",
    "else", "end", "as", "join", "left", "right", "inner", "outer",
    "full", "cross", "on", "group", "by", "order", "having", "union",
    "all", "insert", "into", "overwrite", "table", "partition",
    "create", "alter", "drop", "with", "set", "distinct", "cast",
    "coalesce", "count", "sum", "avg", "min", "max", "current_timestamp",
}


def _build_alias_map(sql_snippet: str) -> dict[str, str]:
    """Return ``{alias: table_name}`` from FROM / JOIN clauses."""
    alias_map: dict[str, str] = {}
    for m in _FROM_TABLE_RE.finditer(sql_snippet):
        table_name = m.group(1)
        alias = m.group(2).lower()
        if alias not in alias_map and alias not in _SQL_KEYWORDS:
            alias_map[alias] = table_name
    return alias_map


def _build_select_expr_map(sql_snippet: str) -> dict[str, str]:
    """
    Return ``{column_name: expression}`` from the SELECT list.

    The "column_name" is either an explicit alias or the last component
    of a qualified reference.
    """
    select_match = _SELECT_BLOCK_RE.search(sql_snippet)
    if not select_match:
        return {}
    select_text = select_match.group(1)

    expr_map: dict[str, str] = {}
    exprs = _split_select_list(select_text)
    for expr in exprs:
        expr = expr.strip()
        if not expr:
            continue
        col, body = _parse_select_expr(expr)
        if col and body:
            expr_map[col] = body
    return expr_map


def _extract_select_exprs(sql_snippet: str) -> dict[str, str]:
    """Convenience: alias for _build_select_expr_map."""
    return _build_select_expr_map(sql_snippet)


# ── SELECT list helpers ─────────────────────────────────────────────────────

def _split_select_list(select_text: str) -> list[str]:
    """Split a SELECT expression list on commas, respecting nested parens."""
    parts: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(select_text):
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == ',' and depth == 0:
            parts.append(select_text[start:i])
            start = i + 1
    parts.append(select_text[start:])
    return parts


def _parse_select_expr(expr: str) -> tuple[str | None, str | None]:
    """
    Return (column_name, source_expression) for a single SELECT expression.

    Handles: ``alias.col AS name``, ``alias.col``, ``func(...) AS name``, ``col``.
    """
    expr = expr.strip()
    if not expr:
        return None, None

    # Check for explicit alias:  expr [AS] alias
    alias_match = re.search(r'(?i)\s+AS\s+(\w+)\s*$', expr)
    if alias_match:
        col_name = alias_match.group(1).lower()
        body = expr[:alias_match.start()].strip()
        return col_name, body

    # No AS — look for a qualified reference as the last token
    # e.g. "uc.user_id" -> col=user_id, body=uc.user_id
    tokens = expr.split()
    last = tokens[-1] if tokens else ""
    dot_match = _QUALIFIED_COL_RE.match(last)
    if dot_match:
        return dot_match.group(2).lower(), last.strip()

    # Bare column name
    col_name = re.sub(r'[^a-zA-Z0-9_]', '', last).strip().lower()
    return col_name if col_name else None, expr.strip()


# ── qualified column extraction ─────────────────────────────────────────────

def _extract_qualified_cols(sql_snippet: str) -> list[tuple[str, str]]:
    """Extract all ``(alias, column)`` pairs from a SELECT list."""
    select_match = _SELECT_BLOCK_RE.search(sql_snippet)
    if not select_match:
        return []
    select_text = select_match.group(1)

    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for m in _QUALIFIED_COL_RE.finditer(select_text):
        pair = (m.group(1).lower(), m.group(2).lower())
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    return pairs


# ── recursive column tracer ─────────────────────────────────────────────────

def _trace_source(
    alias: str,
    col: str,
    tail_alias_map: dict[str, str],
    tail_exprs: dict[str, str],
    cte_alias_maps: dict[str, dict[str, str]],
    cte_expr_maps: dict[str, dict[str, str]],
    _depth: int = 0,
) -> str | None:
    """
    Recursively trace ``alias.col`` back to an original ``schema.table.column``.

    Args:
        alias: table alias from the outer query
        col: column name
        tail_alias_map: alias -> table/CTE-name map for the outer query
        tail_exprs: column -> expression map for the outer query
        cte_alias_maps: per-CTE alias -> table maps
        cte_expr_maps: per-CTE column -> expression maps

    Returns:
        ``schema.table.column`` FQN, or None if tracing fails.
    """
    if _depth > 5:                     # safety valve
        return None

    # What does 'alias' refer to?
    table_name = tail_alias_map.get(alias)
    if table_name is None:
        # Not found in outer map — maybe it's a CTE reference at this level
        return None

    # If it's a CTE (listed in cte_alias_maps), we need to look inside it.
    if table_name in cte_alias_maps:
        inner_exprs = cte_expr_maps.get(table_name, {})
        inner_alias_map = cte_alias_maps.get(table_name, {})

        # Find the expression that produces 'col' in this CTE's SELECT
        expr = inner_exprs.get(col)
        if expr is None:
            return None

        # If the expression is another qualified reference, recurse.
        dot_match = _QUALIFIED_COL_RE.match(expr)
        if dot_match:
            inner_alias = dot_match.group(1).lower()
            inner_col = dot_match.group(2).lower()
            return _trace_source(
                inner_alias, inner_col,
                inner_alias_map, inner_exprs,
                cte_alias_maps, cte_expr_maps,
                _depth + 1,
            )

        # Expression is something else (function call, literal, bare column).
        # Try to find it in inner_alias_map by looking for the column in
        # inner_exprs values.
        for inner_col, inner_expr in inner_exprs.items():
            if inner_expr == expr:
                inner_dot = _QUALIFIED_COL_RE.match(inner_expr)
                if inner_dot:
                    inner_alias = inner_dot.group(1).lower()
                    inner_c = inner_dot.group(2).lower()
                    return _trace_source(
                        inner_alias, inner_c,
                        inner_alias_map, inner_exprs,
                        cte_alias_maps, cte_expr_maps,
                        _depth + 1,
                    )
                # Bare column — find which inner table has it
                for i_alias, i_table in inner_alias_map.items():
                    if i_table not in cte_alias_maps:
                        # Physical table — use source_tables for FQN
                        # Try to find a matching source table
                        for st in _all_source_tables(cte_alias_maps, cte_expr_maps):
                            if st.endswith("." + i_table) or st.rsplit(".", 1)[-1] == i_table:
                                return f"{st}.{inner_col}"
                        return f"{i_table}.{inner_col}"
            break

        return None

    # Not a CTE — it's a direct table reference.
    return f"{table_name}.{col}"


def _all_source_tables(
    cte_alias_maps: dict[str, dict[str, str]],
    cte_expr_maps: dict[str, dict[str, str]],
) -> set[str]:
    """Collect all physical table names referenced across all CTEs."""
    tables: set[str] = set()
    for alias_map in cte_alias_maps.values():
        for table_name in alias_map.values():
            tables.add(table_name)
    return tables


# ── file/directory helpers ──────────────────────────────────────────────────

def parse_file(path: Path) -> ParseResult:
    """Parse a single .sql file."""
    content = path.read_text(encoding="utf-8")
    result = parse_sql(content)
    result.owner = str(path)
    return result


def parse_directory(root: Path) -> list[ParseResult]:
    """Walk *root* recursively and parse every .sql file."""
    results: list[ParseResult] = []
    for path in sorted(root.rglob("*.sql")):
        results.append(parse_file(path))
    return results
