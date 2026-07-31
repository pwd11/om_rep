"""
测试用例管理器。

通过 OpenMetadata MCP 工具批量创建数据质量测试用例。
读取 monitor_config.json 中声明的表和测试规格，调用 MCP create_test_case。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


def load_monitor_config(config_path: str | Path) -> dict[str, Any]:
    """加载监控配置文件"""
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"监控配置文件不存在: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def build_test_case_params(table_entry: dict, test_spec: dict) -> dict[str, Any]:
    """
    根据配置构建 create_test_case 所需的参数。

    Args:
        table_entry: monitor_config 中的表条目，包含 fqn 字段
        test_spec: 单条测试规格，包含 type, entity_type, params, column 等

    Returns:
        可直接传给 MCP create_test_case 的参数字典
    """
    table_fqn = table_entry["fqn"]
    test_type = test_spec["type"]
    entity_type = test_spec.get("entity_type", "TABLE")

    # 生成有意义的测试用例名称
    suffix = f"_{test_spec['column']}" if test_spec.get("column") else ""
    name = f"{_table_short_name(table_fqn)}{suffix}_{test_type}"

    # 构建参数列表
    parameter_values = []
    for key, value in test_spec.get("params", {}).items():
        parameter_values.append({
            "name": _param_name_map(key),
            "value": str(value),
        })

    result = {
        "name": name,
        "fqn": table_fqn,
        "testDefinitionName": test_type,
        "parameterValues": parameter_values,
        "entityType": entity_type,
        "description": test_spec.get("description", f"Auto-generated: {test_type} on {table_fqn}"),
    }

    if entity_type == "COLUMN" and test_spec.get("column"):
        result["columnName"] = test_spec["column"]

    return result


def _table_short_name(fqn: str) -> str:
    """从 FQN 提取表短名，例如 hive-test.default.youxin_dw.xxx → youxin_dw_xxx"""
    parts = fqn.split(".")
    return "_".join(parts[-2:]) if len(parts) >= 2 else fqn


def _param_name_map(key: str) -> str:
    """
    将 monitor_config 中的简写参数名映射为 OM test definition 的参数名。

    OM 的参数名因测试定义而异，这里做一层映射转换。
    """
    mapping = {
        "minValue": "minValue",
        "maxValue": "maxValue",
        "missingCountValue": "missingCountValue",
        "missingValueMatch": "missingValueMatch",
        "minCount": "minValue",
        "maxCount": "maxValue",
        "value": "value",
    }
    return mapping.get(key, key)


def generate_setup_report(test_specs: list[dict],
                          results: list[dict],
                          output_dir: str | Path = "reports") -> Path:
    """
    生成测试用例创建报告。

    Args:
        test_specs: 尝试创建的测试规格列表
        results: 每个规格的创建结果 ({"spec": ..., "success": bool, "message": str})
        output_dir: 输出目录

    Returns:
        报告文件路径
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "batch_id": str(uuid4()),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total": len(results),
        "success": sum(1 for r in results if r.get("success")),
        "failed": sum(1 for r in results if not r.get("success")),
        "details": results,
    }

    filename = f"test_setup_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"
    filepath = output_dir / filename

    # 原子写入
    tmp = filepath.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(filepath)
    # Windows 上 os.replace 对跨驱动器可能失败，用 Path.replace 兜底

    return filepath


def collect_test_specs(config_path: str | Path = "monitor_config.json") -> list[dict]:
    """
    从监控配置中收集所有需要创建的测试用例参数。

    Returns:
        create_test_case 参数字典列表，可直接传给 MCP 工具
    """
    config = load_monitor_config(config_path)
    specs = []
    for table_entry in config.get("tables", []):
        for test_spec in table_entry.get("tests", []):
            specs.append(build_test_case_params(table_entry, test_spec))
    return specs
