"""Safe scan → parse → diff → OpenMetadata synchronization command."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from om_lineage.config import Settings
from om_lineage.diff import calculate_diff, deletion_ratio
from om_lineage.parser import parse_directory
from om_lineage.snapshot_store import SnapshotStore, build_snapshot


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reconcile SQL lineage with OpenMetadata",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true",
                      help="write changes to OpenMetadata")
    mode.add_argument("--dry-run", action="store_true",
                      help="only parse and show differences (default)")
    parser.add_argument("--sql-dir", type=Path,
                        default=Path(__file__).resolve().parent.parent / "hqls")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("--no-delete", action="store_true",
                        help="apply additions/updates but retain pending deletes")
    parser.add_argument("--allow-delete", action="store_true",
                        help="explicitly allow deletion within safety threshold")
    return parser.parse_args()


def _edge_names(edges) -> list[str]:
    return [edge.key for edge in edges]


def main() -> int:
    args = arguments()
    settings = Settings.from_env()
    root = args.sql_dir.resolve()
    state_dir = (args.state_dir or root / "state").resolve()
    report_dir = (args.report_dir or root / "reports").resolve()

    # ── parse ────────────────────────────────────────────────────────────
    results = parse_directory(root)
    current = build_snapshot(results, settings)

    # ── diff ─────────────────────────────────────────────────────────────
    store = SnapshotStore(state_dir)
    previous = store.load_successful()
    store.write_current(current)
    diff = calculate_diff(previous, current)

    failures = [item for item in results if not item.parse_success]
    ratio = deletion_ratio(diff, previous)

    report = {
        "batch_id": current.batch_id,
        "mode": "apply" if args.apply else "dry-run",
        "sql_files": len(results),
        "parse_failures": [
            {"file": item.owner, "error": item.error} for item in failures
        ],
        "add": _edge_names(diff.add),
        "update": _edge_names(diff.update),
        "delete": _edge_names(diff.delete),
        "unchanged": _edge_names(diff.unchanged),
        "delete_ratio": ratio,
        "applied": [],
        "errors": [],
        "snapshot_committed": False,
    }

    print(json.dumps(report, ensure_ascii=False, indent=2))
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"{current.batch_id}.json"

    # ── dry-run ──────────────────────────────────────────────────────────
    if not args.apply:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        print(f"Dry-run report: {report_path}")
        return 1 if failures else 0

    # ── safety checks ────────────────────────────────────────────────────
    if not results:
        report["errors"].append(f"no SQL files found under {root}; apply blocked")
    if failures:
        report["errors"].append("parse failure: apply blocked")
    if diff.delete and not args.no_delete and not (args.allow_delete or settings.allow_delete):
        report["errors"].append("deletions found; use --allow-delete or --no-delete")
    if diff.delete and not args.no_delete and ratio > settings.max_delete_ratio:
        report["errors"].append(
            f"delete ratio {ratio:.2%} exceeds "
            f"LINEAGE_MAX_DELETE_RATIO {settings.max_delete_ratio:.2%}"
        )
    if report["errors"]:
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        print("Apply blocked by safety checks: " + "; ".join(report["errors"]))
        return 2

    # ── apply ────────────────────────────────────────────────────────────
    try:
        from om_lineage.om_client import OMClient

        client = OMClient(settings)
        missing = client.validate(diff.add + diff.update + diff.unchanged)
        if missing:
            raise RuntimeError("tables missing in OM: " + ", ".join(missing))

        to_delete = [] if args.no_delete else diff.delete
        applied = client.apply(diff.add, diff.update, to_delete)
        report["applied"], report["errors"] = applied.applied, applied.errors

        if applied.successful:
            if args.no_delete:
                # Keep old edges as pending work without losing additions/updates.
                committed = Snapshot.from_dict(current.to_dict())
                committed.edges.update({e.key: e for e in diff.delete})
                store.commit(committed)
            else:
                store.commit(current)
            report["snapshot_committed"] = True
    except Exception as exc:
        report["errors"].append(str(exc))

    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(f"Run report: {report_path}")
    return 0 if report["snapshot_committed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
