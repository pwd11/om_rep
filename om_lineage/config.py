"""Runtime configuration loaded from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    value = os.getenv(name)
    return default if value is None else float(value)


@dataclass(frozen=True)
class Settings:
    """Global settings. All fields can be overridden via environment variables."""

    # ── OpenMetadata connection ──
    om_host: str = "http://10.60.6.27:8585/api"
    om_jwt_token: str = "eyJraWQiOiJHYjM4OWEtOWY3Ni1nZGpzLWE5MmotMDI0MmJrOTQzNTYiLCJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJvcGVuLW1ldGFkYXRhLm9yZyIsInN1YiI6ImFkbWluIiwicm9sZXMiOlsiQWRtaW4iXSwiZW1haWwiOiJhZG1pbkBvcGVuLW1ldGFkYXRhLm9yZyIsImlzQm90IjpmYWxzZSwidG9rZW5UeXBlIjoiUEVSU09OQUxfQUNDRVNTIiwidXNlcm5hbWUiOiJhZG1pbiIsInByZWZlcnJlZF91c2VybmFtZSI6ImFkbWluIiwiaWF0IjoxNzg0MDIzODAyLCJleHAiOjE3ODkyMDc4MDJ9.RloDq_jDb-jD4yQZhJ6mVJKxUi1BQ7jj8ud6qBCJMAzdUIreUoMrpwVhEJ6hsYgpY88b6MQdniO3KYQqwdVmvE7tM8JK8MTkNkqPxbFXaE6YfqM9IHnB9ksSCcLRbR8d5gMyRtBYmFSDoaV5ReHeo5Y3kLfk6q_aHKtRuO4XQpfKSOviBhC8BnkNX08dCFlnrwDtTO-qNytcPhFQeCV8VpEvH84MnlxROcTk0YNtISIzbQQe9jhKgSg788BaiowDDp3oJpiFBUyq_oOCRhD8RNzvbXM5k8_U69Fo2BHlKGhqj55u6hveFqGO7fyTksx8bzF-zUprqwO_D4a44YgQTg"
    service_name: str = "hive-test"
    database_name: str = "default"

    # ── lineage behaviour ──
    max_delete_ratio: float = 0.25          # safety cap for deletions
    allow_delete: bool = False              # explicit delete opt-in

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            om_host=os.getenv("OM_HOST", cls.om_host),
            om_jwt_token=os.getenv("OM_JWT_TOKEN", cls.om_jwt_token),
            service_name=os.getenv("OM_SERVICE_NAME", cls.service_name),
            database_name=os.getenv("OM_DATABASE_NAME", cls.database_name),
            max_delete_ratio=_float("LINEAGE_MAX_DELETE_RATIO", cls.max_delete_ratio),
            allow_delete=_bool("LINEAGE_ALLOW_DELETE", cls.allow_delete),
        )

    def normalize_table(self, table_name: str) -> str:
        """
        Normalise a table name from the parser.

        The LineageParser uses ``<default>`` when a table isn't schema-qualified.
        Replace it with the configured ``database_name`` so FQNs are consistent.
        """
        return table_name.replace("<default>", self.database_name)

    def table_fqn(self, table_name: str) -> str:
        """
        Build the fully-qualified table name.

        If *table_name* already starts with ``service.database.``, return it
        unchanged; otherwise prepend ``<om_service_name>.<om_database_name>.``.
        """
        prefix = f"{self.service_name}.{self.database_name}."
        return table_name if table_name.startswith(prefix) else f"{prefix}{table_name}"
