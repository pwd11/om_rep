"""
OpenMetadata 客户端封装。

直接导入 om_lineage.om_client.OMClient 复用 SDK 连接和认证逻辑，
并扩展告警所需的血缘查询、测试结果获取、表元数据查询等方法。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# 确保 om_lineage 包在 sys.path 中（与 om_alert 共享父目录）
_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

from om_lineage.om_client import OMClient
from om_lineage.config import Settings as LineageSettings

from om_alert.config import Settings
from om_alert.models import TestResult


class AlertOMClient:
    """
    告警 OM 客户端。

    封装 om_lineage 的 OMClient，提供告警场景需要的高层方法。
    所有 OM SDK 调用都通过 self._sdk (om_lineage.om_client.OMClient 实例)。
    """

    def __init__(self, settings: Settings):
        """
        初始化客户端。

        将 om_alert 的 Settings 转换为 om_lineage 的 Settings，
        然后复用 om_lineage 的 OMClient 做 SDK 初始化和认证。
        """
        # 转换 Settings，两个 dataclass 的 OM 字段命名一致
        lineage_settings = LineageSettings(
            om_host=settings.om_host,
            om_jwt_token=settings.om_jwt_token,
            service_name=settings.om_service_name,
            database_name=settings.om_database_name,
        )
        self._sdk = OMClient(lineage_settings)
        self.settings = settings
        # 缓存表元数据，避免重复 API 调用
        self._table_cache: dict[str, dict] = {}

    # ==================== 表元数据 ====================

    def get_table_details(self, fqn: str) -> dict:
        """
        获取表的完整元数据。

        返回包含列信息 (name, dataType, description)、owner、tags 等的字典。
        结果会缓存以便后续血缘分析复用。
        """
        if fqn in self._table_cache:
            return self._table_cache[fqn] #有缓存直接读缓存

        table = self._sdk._table(fqn)  # 复用 om_lineage OMClient 的缓存查询
        if table is None:
            return {}

        details = {
            "fqn": str(table.fullyQualifiedName.root) if hasattr(table.fullyQualifiedName, "root") else str(table.fullyQualifiedName),
            "name": getattr(table, "name", ""),
            "display_name": getattr(table, "displayName", ""),
            "description": getattr(table, "description", ""),
            "columns": [],
            "owner": str(getattr(table, "owner", {})) if getattr(table, "owner", None) else "",
            "tags": [str(t) for t in (getattr(table, "tags", None) or [])],
        }

        # 提取列信息
        for col in (getattr(table, "columns", None) or []):
            col_info = {
                "name": str(getattr(col, "name", "")),
                "data_type": str(getattr(col, "dataType", "")),
                "description": str(getattr(col, "description", "")),
                "fqn": str(col.fullyQualifiedName.root) if hasattr(col.fullyQualifiedName, "root") else str(getattr(col, "fullyQualifiedName", "")),
            }
            details["columns"].append(col_info)

        self._table_cache[fqn] = details
        return details

    def get_column_names(self, fqn: str) -> list[str]:
        """获取表的所有列名"""
        details = self.get_table_details(fqn)
        return [c["name"] for c in details.get("columns", [])]

    # ==================== 血缘查询 ====================

    def get_table_lineage(self, table_fqn: str, upstream_depth: int = 3,
                          downstream_depth: int = 3) -> dict:
        """
        查询表的双向血缘。

        返回包含 upstream 和 downstream 节点和边的字典，结构遵循
        OpenMetadata get_lineage_by_name API 响应格式。
        """
        try:
            from metadata.generated.schema.entity.data.table import Table
            lineage = self._sdk.metadata.get_lineage_by_name(
                entity=Table,
                fqn=table_fqn,
                up_depth=upstream_depth,
                down_depth=downstream_depth,
            )
            return self._parse_lineage_response(lineage, table_fqn)
        except Exception as exc:
            print(f"[AlertOMClient] 血缘查询失败: {table_fqn}: {exc}")
            return {"root": table_fqn, "upstream": [], "downstream": [], "edges": []}

    def _parse_lineage_response(self, lineage, root_fqn: str) -> dict:
        """将 OM lineage 响应解析为结构化字典"""
        result = {
            "root": root_fqn,
            "upstream": [],
            "downstream": [],
            "edges": [],
        }

        # 解析上游节点
        for node in (getattr(lineage, "upstream_edges", None) or []):
            # 每个节点可能是 EntityReference 或 dict
            if hasattr(node, "fromEntity"):
                entity = node.fromEntity
                fqn = str(entity.fullyQualifiedName.root) if hasattr(entity.fullyQualifiedName, "root") else str(getattr(entity, "fullyQualifiedName", ""))
                result["upstream"].append({
                    "fqn": fqn,
                    "type": str(getattr(entity, "type", "table")),
                    "name": str(getattr(entity, "name", "")),
                })

        # 解析下游节点
        for node in (getattr(lineage, "downstream_edges", None) or []):
            if hasattr(node, "toEntity"):
                entity = node.toEntity
                fqn = str(entity.fullyQualifiedName.root) if hasattr(entity.fullyQualifiedName, "root") else str(getattr(entity, "fullyQualifiedName", ""))
                result["downstream"].append({
                    "fqn": fqn,
                    "type": str(getattr(entity, "type", "table")),
                    "name": str(getattr(entity, "name", "")),
                })

            # 提取列级血缘
            columns_result = self._extract_column_lineage(node)
            if columns_result:
                result["edges"].append(columns_result)

        return result

    def _extract_column_lineage(self, node) -> dict | None:
        """从血缘节点提取列级映射"""
        try:
            details = getattr(node, "lineageDetails", None)
            if details is None:
                return None
            col_lineage = getattr(details, "columnsLineage", None) or []
            columns = []
            for cl in col_lineage:
                from_cols = [str(c) for c in (getattr(cl, "fromColumns", None) or [])]
                to_col = str(getattr(cl, "toColumn", ""))
                if from_cols and to_col:
                    columns.append({"from_columns": from_cols, "to_column": to_col})
            return {"columns_lineage": columns} if columns else None
        except Exception:
            return None

    # ==================== 测试结果查询 ====================

    def get_test_results(self, table_fqn: str) -> list[TestResult]:
        """
        获取指定表上所有测试用例的最新执行结果。

        使用 OM REST API 直接查询，不依赖 SDK 中可能变动的内部对象模型。
        API: GET /v1/dataQuality/testCases?entityLink=...&fields=testCaseResult
        文档: https://docs.open-metadata.org/v1.13.x/api-reference/data-quality/test-cases/list
        """
        import httpx

        try:
            # OM 中 entityLink 格式: <#E::table::fqn>
            entity_link = f"<#E::table::{table_fqn}>"
            url = f"{self.settings.om_host}/v1/dataQuality/testCases"

            headers = {"Authorization": f"Bearer {self.settings.om_jwt_token}"}
            if not self.settings.om_jwt_token:
                headers = {}  # 如果没配 token，让 SDK 用自己的认证

            # 通过 REST API 列出该表关联的所有测试用例（含最近一次执行结果）
            response = httpx.get(
                url,
                headers=headers,
                params={
                    "entityLink": entity_link,
                    "fields": "testCaseResult,testDefinition",
                    "limit": 100,
                },
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()

            test_cases = data.get("data", [])
            print(f"[AlertOMClient] 表 {table_fqn} 查询到 {len(test_cases)} 个测试用例")

            results: list[TestResult] = []
            for tc in test_cases:
                result = self._parse_test_case_from_dict(tc, table_fqn)
                if result:
                    results.append(result)

            return results

        except Exception as exc:
            print(f"[AlertOMClient] 测试结果查询失败: {table_fqn}: {exc}")
            return []

    def _parse_test_case_from_dict(self, tc: dict, table_fqn: str) -> TestResult | None:
        """将 REST API 返回的测试用例字典解析为 TestResult"""
        try:
            result_data = tc.get("testCaseResult")
            if not result_data:
                return None

            status = result_data.get("testCaseStatus", "Unknown")
            definition = tc.get("testDefinition", {}) or {}
            def_name = definition.get("fullyQualifiedName", "")

            # entityLink 格式: <#E::table::fqn::column::colName> 或 <#E::table::fqn>
            entity_link = tc.get("entityLink", "")
            column_name = None
            if "::column::" in entity_link:
                column_name = entity_link.rsplit("::", 1)[-1].rstrip(">")

            return TestResult(
                test_case_name=tc.get("name", "unknown"),
                test_case_fqn=tc.get("fullyQualifiedName", ""),
                table_fqn=table_fqn,
                column_name=column_name,
                status=status,
                failure_message=str(result_data.get("result", "") or ""),
            )
        except Exception:
            return None

    def get_failed_tests(self, table_fqn: str) -> list[TestResult]:
        """获取指定表上失败的测试用例"""
        all_results = self.get_test_results(table_fqn)
        return [r for r in all_results if r.is_failed()]

    # ==================== 辅助方法 ====================

    def table_exists(self, fqn: str) -> bool:

        """检查表是否在 OM 中存在"""
        try:
            return self._sdk._table(fqn) is not None
        except Exception:
            return False


if __name__ == "__main__":
    settings = Settings()
    fqn = settings.table_fqn("hive-test.default.default.test_ods_trade")
    client = AlertOMClient(settings)
    details = client.get_test_results(fqn)
    # print()
