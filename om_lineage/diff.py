"""Diff two snapshots to produce a change set."""
from __future__ import annotations

from om_lineage.models import Diff, Edge, Snapshot


def _edge_changed(old: Edge, new: Edge) -> bool:
    """Return True if *new* differs in a meaningful way from *old*."""
    if old.source_fqn != new.source_fqn or old.target_fqn != new.target_fqn:
        return True

    # Compare columns (order-independent)
    old_cols = {(c.source_column, c.target_column) for c in old.columns}
    new_cols = {(c.source_column, c.target_column) for c in new.columns}
    if old_cols != new_cols:
        return True

    # Compare owners
    if sorted(old.owners) != sorted(new.owners):
        return True

    # Compare SQL queries
    if old.sql_queries != new.sql_queries:
        return True

    return False


def calculate_diff(previous: Snapshot, current: Snapshot) -> Diff:
    """Compare two snapshots and classify each edge."""
    diff = Diff()

    prev_keys = set(previous.edges.keys())
    curr_keys = set(current.edges.keys())

    for key in sorted(curr_keys - prev_keys):
        diff.add.append(current.edges[key])

    for key in sorted(prev_keys - curr_keys):
        diff.delete.append(previous.edges[key])

    for key in sorted(prev_keys & curr_keys):
        if _edge_changed(previous.edges[key], current.edges[key]):
            diff.update.append(current.edges[key])
        else:
            diff.unchanged.append(current.edges[key])

    return diff


def deletion_ratio(diff: Diff, previous: Snapshot) -> float:
    """Return the fraction of previous edges that would be deleted."""
    total = len(previous.edges)
    if total == 0:
        return 0.0
    return len(diff.delete) / total
