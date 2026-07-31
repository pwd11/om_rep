from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from om_lineage.config import Settings
from om_lineage.diff import calculate_diff, deletion_ratio
from om_lineage.models import ColumnEdge, Edge, ParseResult, Snapshot
from om_lineage.snapshot_store import SnapshotStore, build_snapshot


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(service_name="svc", database_name="db")

    def result(self, owner="a.sql", source="raw.a", target="dw.b", column="id"):
        return ParseResult(
            owner=owner, hash="hash", parse_success=True,
            source_tables=[source], target_tables=[target],
            column_lineage=[ColumnEdge(
                source_column=f"{source}.{column}",
                target_column=f"{target}.{column}",
            )],
            sql="insert ...",
        )

    def test_add_update_delete(self):
        empty = Snapshot()
        first = build_snapshot([self.result()], self.settings)
        self.assertEqual(1, len(calculate_diff(empty, first).add))

        changed = build_snapshot([self.result(column="user_id")], self.settings)
        self.assertEqual(1, len(calculate_diff(first, changed).update))

        removed = build_snapshot([], self.settings)
        diff = calculate_diff(first, removed)
        self.assertEqual(1, len(diff.delete))
        self.assertEqual(1.0, deletion_ratio(diff, first))

    def test_shared_edge_survives_one_owner_removal(self):
        first = build_snapshot(
            [self.result("a.sql"), self.result("b.sql")], self.settings,
        )
        second = build_snapshot([self.result("b.sql")], self.settings)
        diff = calculate_diff(first, second)
        self.assertFalse(diff.delete)
        self.assertEqual(["b.sql"], diff.update[0].owners)

    def test_parse_failure_creates_no_edge_and_is_recorded(self):
        failed = ParseResult("bad.sql", "hash", False, error="bad syntax")
        snapshot = build_snapshot([failed], self.settings)
        self.assertFalse(snapshot.edges)
        self.assertFalse(snapshot.files["bad.sql"]["parse_success"])

    def test_snapshot_roundtrip(self):
        snapshot = build_snapshot([self.result()], self.settings)
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            store.commit(snapshot)
            loaded = store.load_successful()
        self.assertEqual(snapshot.to_dict(), loaded.to_dict())

    def test_empty_scan_does_not_create_edges(self):
        snapshot = build_snapshot([], self.settings)
        self.assertEqual({}, snapshot.files)
        self.assertEqual({}, snapshot.edges)


if __name__ == "__main__":
    unittest.main()
