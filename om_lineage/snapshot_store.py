"""Snapshot persistence — build, save, and load snapshots."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from om_lineage.config import Settings
from om_lineage.models import Edge, ParseResult, Snapshot


# ── Build ────────────────────────────────────────────────────────────────────

def build_snapshot(results: list[ParseResult], settings: Settings) -> Snapshot:
    """Merge a list of parse results into a single Snapshot."""
    files: dict[str, dict[str, Any]] = {}
    edges: dict[str, Edge] = {}

    for item in results:
        files[item.owner] = {
            "hash": item.hash,
            "parse_success": item.parse_success,
            "error": item.error,
        }
        if not item.parse_success:
            continue

        for source in item.source_tables:
            for target in item.target_tables:
                src_fqn = settings.table_fqn(settings.normalize_table(source))
                tgt_fqn = settings.table_fqn(settings.normalize_table(target))
                edge = Edge(source_fqn=src_fqn, target_fqn=tgt_fqn)
                key = edge.key

                if key in edges:
                    existing = edges[key]
                    existing.owners.append(item.owner)
                    existing.sql_queries[item.owner] = item.sql
                    # Merge column lineage — dedupe by (source_column, target_column)
                    seen = {(c.source_column, c.target_column) for c in existing.columns}
                    for ce in item.column_lineage:
                        pair = (ce.source_column, ce.target_column)
                        if pair not in seen:
                            existing.columns.append(ce)
                            seen.add(pair)
                else:
                    edge.owners.append(item.owner)
                    edge.sql_queries[item.owner] = item.sql
                    edge.columns = list(item.column_lineage)
                    edges[key] = edge

    # Deterministic ordering
    for edge in edges.values():
        edge.owners = sorted(set(edge.owners))
        edge.columns = sorted(edge.columns, key=lambda c: (c.source_column, c.target_column))

    return Snapshot(files=files, edges=edges)


# ── Store ────────────────────────────────────────────────────────────────────

class SnapshotStore:
    """Persist snapshots to a directory on disk using atomic writes."""

    CURRENT = "current_snapshot.json"
    SUCCESSFUL = "last_successful_snapshot.json"

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # read
    # ------------------------------------------------------------------

    def load_current(self) -> Snapshot:
        return self._load(self._dir / self.CURRENT)

    def load_successful(self) -> Snapshot:
        return self._load(self._dir / self.SUCCESSFUL)

    def _load(self, path: Path) -> Snapshot:
        if not path.exists():
            return Snapshot()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return Snapshot.from_dict(data)
        except (json.JSONDecodeError, KeyError):
            return Snapshot()

    # ------------------------------------------------------------------
    # write (atomic: write temp → replace)
    # ------------------------------------------------------------------

    def write_current(self, snapshot: Snapshot) -> None:
        self._atomic_write(self._dir / self.CURRENT, snapshot.to_dict())

    def commit(self, snapshot: Snapshot) -> None:
        """Persist the snapshot as the new 'last successful' state."""
        self._atomic_write(self._dir / self.SUCCESSFUL, snapshot.to_dict())

    @staticmethod
    def _atomic_write(path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
