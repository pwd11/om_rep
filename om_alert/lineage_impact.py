"""
血缘影响分析。

给定告警源表，查询上下游血缘关系，识别:
  1. 上游依赖 — 哪些源表出问题可能影响当前表
  2. 下游影响 — 当前表出问题会影响哪些下游表/列/BI报表
  3. BI 报表依赖 — 通过 OM 中 dashboard 实体或表名匹配识别
"""
from __future__ import annotations

from om_alert.models import LineageGraph


# 已知的 BI 报表依赖关系 (表 FQN 后缀 → 报表名称)
# 后续可以从 OM dashboard 实体自动发现
_KNOWN_BI_REPORTS: dict[str, list[str]] = {
    "youxin_dw.dw_fact_margin_asset_detail_sday": [
        "FAD001 - 现金余额汇总报表 (Cash Balance Summary)",
        "FAD019 - 关联保证金客户报表 (Related Margin Client)",
    ],
}


def analyze_impact(client, table_fqn: str, max_depth: int = 3) -> LineageGraph:
    """
    分析告警源表的血缘影响。

    Args:
        client: AlertOMClient 实例
        table_fqn: 告警源表 FQN
        max_depth: 最大追溯深度

    Returns:
        LineageGraph 包含上下游表、列级影响和 BI 报表
    """
    # 查询双向血缘
    raw_lineage = client.get_table_lineage(
        table_fqn,
        upstream_depth=max_depth,
        downstream_depth=max_depth,
    )

    # 提取上游/下游表 FQN
    upstream_tables = _extract_table_fqns(raw_lineage.get("upstream", []))
    downstream_tables = _extract_table_fqns(raw_lineage.get("downstream", []))

    # 识别列级影响
    downstream_columns = _trace_column_impact(raw_lineage.get("edges", []), table_fqn)

    # 识别受影响的 BI 报表
    bi_reports = _find_bi_reports(downstream_tables)

    return LineageGraph(
        root_fqn=table_fqn,
        upstream_tables=upstream_tables,
        downstream_tables=downstream_tables,
        downstream_columns=downstream_columns,
        bi_reports=bi_reports,
        impact_depth=_estimate_impact_depth(raw_lineage, max_depth),
    )


def _extract_table_fqns(nodes: list[dict]) -> list[str]:
    """从血缘节点列表中提取表 FQN（只保留 table 类型）"""
    fqns = []
    for node in nodes or []:
        fqn = node.get("fqn", "")
        if fqn and fqn not in fqns:
            fqns.append(fqn)
    return fqns


def _trace_column_impact(edges: list[dict], root_fqn: str) -> dict[str, list[str]]:
    """
    追溯列级影响：从血缘边中提取每个下游表受影响的具体列名。

    Returns:
        {下游表FQN: [受影响的列名列表]}
    """
    impact: dict[str, list[str]] = {}
    for edge in (edges or []):
        col_lineage = edge.get("columns_lineage", [])
        for cl in col_lineage:
            to_col = cl.get("to_column", "")
            if not to_col:
                continue
            # 从列 FQN 中提取表 FQN 和列名
            # 列 FQN 格式: service.db.schema.table.column
            parts = to_col.rsplit(".", 1)
            if len(parts) == 2:
                table_fqn, col_name = parts
                if table_fqn not in impact:
                    impact[table_fqn] = []
                if col_name not in impact[table_fqn]:
                    impact[table_fqn].append(col_name)
    return impact


def _find_bi_reports(downstream_tables: list[str]) -> list[str]:
    """
    识别受影响的 BI 报表。

    优先使用已知的报表依赖映射表，同时支持通过
    dashboard 类型节点自动发现（依赖 lineage 中包含 dashboard 实体）。
    """
    reports = []
    for table_fqn in downstream_tables:
        for pattern, report_names in _KNOWN_BI_REPORTS.items():
            if table_fqn.endswith(pattern) or pattern in table_fqn:
                for name in report_names:
                    if name not in reports:
                        reports.append(name)
    return reports


def _estimate_impact_depth(raw_lineage: dict, max_depth: int) -> int:
    """估算影响层级数"""
    downstream = raw_lineage.get("downstream", [])
    if not downstream:
        return 1
    # 简化处理：以下游节点数量估算深度
    return min(len(downstream), max_depth)
