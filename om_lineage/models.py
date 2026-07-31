"""Domain models for the lineage reconciliation pipeline.

Uses dataclass + ``to_dict`` / ``from_dict`` so everything is JSON-serialisable
without a hard dependency on a particular serialisation framework.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any
from uuid import uuid4


# ── Column edge ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ColumnEdge:
    """A single column-level lineage mapping: ``source_column -> target_column``."""
    source_column: str
    target_column: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ColumnEdge":
        return cls(**{k: v for k, v in data.items()
                       if k in cls.__dataclass_fields__})


# ── Parse result ────────────────────────────────────────────────────────────

@dataclass
class ParseResult:
    """Outcome of parsing a single SQL file."""

    owner: str                                     # relative file path
    hash: str                                      # content hash for change detection
    parse_success: bool = True
    source_tables: list[str] = field(default_factory=list)
    target_tables: list[str] = field(default_factory=list)
    column_lineage: list[ColumnEdge] = field(default_factory=list)
    sql: str = ""                                  # full SQL text
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["column_lineage"] = [ce.to_dict() for ce in self.column_lineage]
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParseResult":
        col_edges = [ColumnEdge.from_dict(c)
                     for c in data.pop("column_lineage", [])]
        return cls(column_lineage=col_edges, **{
            k: v for k, v in data.items() if k in cls.__dataclass_fields__
        })


# ── Edge (table-level) ───────────────────────────────────────────────────────

@dataclass
class Edge:
    """A directed lineage edge between two tables."""
    source_fqn: str
    target_fqn: str
    columns: list[ColumnEdge] = field(default_factory=list)
    owners: list[str] = field(default_factory=list)       # SQL files declaring this edge
    sql_queries: dict[str, str] = field(default_factory=dict)  # owner -> query

    @property
    def key(self) -> str:
        return f"{self.source_fqn} -> {self.target_fqn}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_fqn": self.source_fqn,
            "target_fqn": self.target_fqn,
            "columns": [c.to_dict() for c in self.columns],
            "owners": sorted(self.owners),
            "sql_queries": self.sql_queries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Edge":
        cols = [ColumnEdge.from_dict(c) for c in data.pop("columns", [])]
        return cls(columns=cols, **{
            k: v for k, v in data.items() if k in cls.__dataclass_fields__
        })


# ── Snapshot ─────────────────────────────────────────────────────────────────

@dataclass
class Snapshot:
    """The full desired state at a point in time."""
    batch_id: str = field(default_factory=lambda: str(uuid4()))
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: dict[str, Edge] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "files": self.files,
            "edges": {k: e.to_dict() for k, e in self.edges.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Snapshot":
        files = data.get("files", {})
        edges_raw = data.get("edges", {})
        edges = {k: Edge.from_dict(v) for k, v in edges_raw.items()}
        return cls(batch_id=data.get("batch_id", ""), files=files, edges=edges)


# ── Diff ─────────────────────────────────────────────────────────────────────

@dataclass
class Diff:
    """Change set between two snapshots."""
    add: list[Edge] = field(default_factory=list)
    update: list[Edge] = field(default_factory=list)
    delete: list[Edge] = field(default_factory=list)
    unchanged: list[Edge] = field(default_factory=list)
