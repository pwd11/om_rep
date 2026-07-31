"""
轮询检测器。

遍历 monitor_config.json 中配置的所有表，查询测试用例结果，
筛选出 FAIL 状态的测试，构建 Alert 对象。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from om_alert.config import Settings
from om_alert.models import Alert, TestResult


def load_monitor_tables(config_path: str | Path) -> list[str]:
    """从监控配置中提取所有需要监控的表 FQN 列表"""
    path = Path(config_path)
    if not path.exists():
        print(f"[AlertChecker] 监控配置文件不存在: {path}，返回空列表")
        return []

    config = json.loads(path.read_text(encoding="utf-8"))
    return [t["fqn"] for t in config.get("tables", [])]


def check_table(client, table_fqn: str) -> list[TestResult]:
    """
    检查单张表的测试结果。

    Args:
        client: AlertOMClient 实例
        table_fqn: 表 FQN

    Returns:
        失败的测试结果列表
    """
    try:
        results = client.get_test_results(table_fqn)
        failed = [r for r in results if r.is_failed()]
        if failed:
            print(f"[AlertChecker] {table_fqn}: {len(failed)}/{len(results)} 测试失败")
        return failed
    except Exception as exc:
        print(f"[AlertChecker] 检查表失败 {table_fqn}: {exc}")
        return []


def check_all_tables(client, monitor_config_path: str) -> list[Alert]:
    """
    检查所有监控表的测试结果，返回告警列表。

    Args:
        client: AlertOMClient 实例
        monitor_config_path: 监控配置文件路径

    Returns:
        Alert 列表，每个 Alert 对应一张有测试失败的表
    """
    tables = load_monitor_tables(monitor_config_path) #读取要监控的表的全名
    if not tables:
        print("[AlertChecker] 没有找到需要监控的表")
        return []

    alerts: list[Alert] = []
    for fqn in tables:
        failed = check_table(client, fqn)#通过mcp获取这张表的测试结果
        if failed:
            alert = Alert(
                source="polling",
                source_table_fqn=fqn,
                failed_tests=failed,
            )
            # 简单规则判定严重性
            alert.severity = _evaluate_severity(failed)
            alerts.append(alert)

    return alerts


def _evaluate_severity(failed_tests: list[TestResult]) -> str:
    """
    根据失败测试的类型和数量判定严重性。

    规则:
      - 行数测试失败 (tableRowCount*) → critical (数据完整性)
      - 空值检查失败 (columnValuesMissing*) → high (数据完整性)
      - 值范围异常 (columnValuesToBeBetween) → medium
      - 其他 → medium
      - 多个测试同时失败 → 升级一级
    """
    severity = "medium"

    for test in failed_tests:
        test_type = test.test_case_fqn.lower()
        # 行数异常是最严重的
        if "rowcount" in test_type or "rowinserted" in test_type:
            severity = "critical"
            break
        # 空值检查是高级别
        elif "missingcount" in test_type or "notnull" in test_type:
            severity = "high"
        # 值范围是中级
        elif "between" in test_type:
            if severity != "high":
                severity = "medium"

    # 多测试同时失败 → 升级
    if len(failed_tests) >= 3 and severity == "medium":
        severity = "high"
    elif len(failed_tests) >= 3 and severity == "high":
        severity = "critical"

    return severity
