"""OpenMetadata API client for lineage operations."""
from __future__ import annotations

from dataclasses import dataclass, field

from metadata.generated.schema.api.lineage.addLineage import AddLineageRequest
from metadata.generated.schema.entity.data.table import Table
from metadata.generated.schema.type.entityLineage import (
    ColumnLineage,
    EntitiesEdge,
    EntityReference,
    LineageDetails,
)
from metadata.ingestion.ometa.ometa_api import OpenMetadata

from om_lineage.config import Settings
from om_lineage.models import ColumnEdge, Edge


@dataclass
class AppliedResult:
    applied: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def successful(self) -> bool:
        return bool(self.applied) and not self.errors


class OMClient:
    """Wraps the OpenMetadata SDK for lineage read/write operations."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.metadata = OpenMetadata(
            server_config=OpenMetadata.get_server_config(
                settings.om_host,
                api_version="v1",
            ),
            raw_jwt_token=settings.om_jwt_token,
        )
        self._table_cache: dict[str, object] = {}

    # ── table helpers ────────────────────────────────────────────────────

    def _table(self, fqn: str) -> object | None:
        """Get a Table entity by FQN, with cache."""
        if fqn not in self._table_cache:
            try:
                entity = self.metadata.get_by_name(entity=Table, fqn=fqn)
                self._table_cache[fqn] = entity
            except Exception:
                self._table_cache[fqn] = None
        return self._table_cache[fqn]

    def validate(self, edges: list[Edge]) -> list[str]:
        """Check that all source/target tables exist in OM.

        Returns a list of missing FQNs (empty = all present).
        """
        missing: list[str] = []
        fqns: set[str] = set()
        for e in edges:
            fqns.add(e.source_fqn)
            fqns.add(e.target_fqn)
        for fqn in sorted(fqns):
            if self._table(fqn) is None:
                missing.append(fqn)
        return missing

    # ── lineage operations ───────────────────────────────────────────────

    def apply(self, add: list[Edge], update: list[Edge],
              delete: list[Edge]) -> AppliedResult:
        """Push add/update/delete changes to OpenMetadata."""
        result = AppliedResult()

        for edge in add + update:
            try:
                self._add_edge(edge)
                result.applied.append(edge.key)
            except Exception as exc:
                result.errors.append(f"{edge.key}: {exc}")

        for edge in delete:
            try:
                self._delete_edge(edge)
                result.applied.append(f"deleted: {edge.key}")
            except Exception as exc:
                result.errors.append(f"delete {edge.key}: {exc}")

        return result

    def _add_edge(self, edge: Edge) -> None:
        """Create or update a single lineage edge."""
        from_entity = self._entity_ref(edge.source_fqn)
        to_entity = self._entity_ref(edge.target_fqn)

        details: LineageDetails | None = None
        columns_lineage: list[ColumnLineage] = []
        for ce in edge.columns:
            columns_lineage.append(ColumnLineage(
                fromColumns=[ce.source_column],
                toColumn=ce.target_column,
            ))
        # Also include an entry for table-level lineage (no column mapping)
        if not edge.columns:
            columns_lineage = []

        details = LineageDetails(
            sqlQuery=edge.sql_queries.get(edge.owners[0], "") if edge.owners else "",
            columnsLineage=columns_lineage if columns_lineage else None,
        )

        entities_edge = EntitiesEdge(
            fromEntity=from_entity,
            toEntity=to_entity,
            lineageDetails=details,
        )
        request = AddLineageRequest(edge=entities_edge)
        self.metadata.add_lineage(request)

    def _delete_edge(self, edge: Edge) -> None:
        """Remove a lineage edge by deleting lineage edges between the two tables."""
        # OpenMetadata's delete_lineage_by_source by entity type + id + source
        try:
            table = self._table(edge.source_fqn)
            if table is not None:
                entity_id = str(getattr(table, "id", ""))
                self.metadata.delete_lineage_by_source(
                    entity_type="table",
                    entity_id=entity_id,
                    source="Manual",
                )
        except Exception:
            # If the table is gone, there's nothing to delete — that's fine.
            pass

    def _entity_ref(self, fqn: str) -> EntityReference:
        """Build an EntityReference for a table FQN."""
        table = self._table(fqn)
        if table is None:
            raise RuntimeError(f"Table not found in OpenMetadata: {fqn}")
        return EntityReference(
            id=str(getattr(table, "id", "")),
            type="table",
        )
