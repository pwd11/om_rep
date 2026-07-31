"""
报告生成器。

支持两种输出格式:
  1. JSON — 结构化数据，便于程序消费
  2. Markdown — 通过 Jinja2 模板渲染（若未安装则用内置字符串模板）

使用原子写入方式 (tmp + replace) 避免文件损坏。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from om_alert.models import AlertReport


# ==================== Jinja2 延迟导入 ====================

def _render_markdown(report: AlertReport, severity_label: str) -> str:
    """
    渲染 Markdown 报告。

    优先使用 Jinja2 模板（更灵活），若未安装则用内置的字符串模板。
    """
    try:
        from jinja2 import Template
        template = Template(_MARKDOWN_TEMPLATE_STRING)
        return template.render(report=report, severity_label=severity_label)
    except ImportError:
        # Jinja2 未安装，使用简单的字符串替换
        return _render_markdown_simple(report, severity_label)


# ==================== Markdown 模板内容 ====================

_MARKDOWN_TEMPLATE_STRING = """\
# 🚨 数据质量告警报告

**告警ID**: `{{ report.alert.alert_id }}`
**生成时间**: {{ report.generated_at }}
**触发来源**: {{ report.alert.source }}
**模式**: {% if report.dry_run %}🔍 干跑 (Dry Run){% else %}✅ 正式执行{% endif %}

---

## 📋 告警摘要

| 项目 | 值 |
|---|---|
| 源表 | `{{ report.alert.source_table_fqn }}` |
| 告警时间 | {{ report.alert.received_at }} |
| 严重级别 | **{{ severity_label }}** |
| 失败测试数 | {{ report.alert.failed_tests | length }} |

---

## ❌ 失败测试详情

{% for test in report.alert.failed_tests %}
### {{ loop.index }}. {{ test.test_case_name }}

- **状态**: {{ test.status }}
- **表**: `{{ test.table_fqn }}`
{% if test.column_name %}- **列**: `{{ test.column_name }}`{% endif %}
{% if test.actual_value is not none %}- **实际值**: {{ test.actual_value }}{% endif %}
{% if test.min_bound is not none %}- **下界**: {{ test.min_bound }}{% endif %}
{% if test.max_bound is not none %}- **上界**: {{ test.max_bound }}{% endif %}
{% if test.failure_message %}- **失败信息**: {{ test.failure_message }}{% endif %}

{% endfor %}

---

## 🔗 血缘影响分析

{% if report.lineage %}
### 上游依赖 ({{ report.lineage.upstream_tables | length }} 张表)
{% for t in report.lineage.upstream_tables %}
- `{{ t }}`
{% else %}
- 无上游依赖数据
{% endfor %}

### 下游影响 ({{ report.lineage.downstream_tables | length }} 张表)
{% for t in report.lineage.downstream_tables %}
- `{{ t }}`
{% else %}
- 无下游影响数据
{% endfor %}

{% if report.lineage.downstream_columns %}
### 列级影响
{% for table, cols in report.lineage.downstream_columns.items() %}
- **{{ table }}** → 受影响列: {{ cols | join(', ') }}
{% endfor %}
{% endif %}

{% if report.lineage.bi_reports %}
### 受影响 BI 报表
{% for r in report.lineage.bi_reports %}
- {{ r }}
{% endfor %}
{% endif %}

{% else %}
> ⚠️ 血缘分析不可用
{% endif %}

---

## 🤖 大模型分析建议

{% if report.recommendation %}
{% set rec = report.recommendation %}

> **置信度**: {{ (rec.confidence * 100) | round(0) | int }}%

### 根因分析
{{ rec.root_cause_summary }}

### 严重程度评估
{{ rec.severity_assessment }}

### 业务影响
{{ rec.affected_business }}

### 建议措施
{% for action in rec.recommended_actions %}
{{ loop.index }}. {{ action }}
{% endfor %}

### 建议负责人
{% for owner in rec.suggested_owners %}
- {{ owner }}
{% endfor %}

{% else %}
> ⚠️ LLM 分析不可用（干跑模式或 LLM 未配置）
{% endif %}

---

## ⏱️ 时间线

- **告警接收**: {{ report.alert.received_at }}
- **分析生成**: {{ report.generated_at }}

---
*由 om_alert 自动生成 | Batch: `{{ report.batch_id }}`*
"""


def _render_markdown_simple(report: AlertReport, severity_label: str) -> str:
    """
    不使用 Jinja2 的简单 Markdown 渲染（降级方案）。

    用 Python 字符串拼接，功能等同于 Jinja2 模板但不需要额外依赖。
    """
    alert = report.alert
    lineage = report.lineage
    rec = report.recommendation

    lines = [
        "# 🚨 数据质量告警报告",
        "",
        f"**告警ID**: `{alert.alert_id}`",
        f"**生成时间**: {report.generated_at}",
        f"**触发来源**: {alert.source}",
        f"**模式**: {'🔍 干跑 (Dry Run)' if report.dry_run else '✅ 正式执行'}",
        "",
        "---",
        "",
        "## 📋 告警摘要",
        "",
        f"| 项目 | 值 |",
        f"|---|---|",
        f"| 源表 | `{alert.source_table_fqn}` |",
        f"| 告警时间 | {alert.received_at} |",
        f"| 严重级别 | **{severity_label}** |",
        f"| 失败测试数 | {len(alert.failed_tests)} |",
        "",
        "---",
        "",
        "## ❌ 失败测试详情",
        "",
    ]

    # 失败测试列表
    for i, test in enumerate(alert.failed_tests, 1):
        lines.append(f"### {i}. {test.test_case_name}")
        lines.append("")
        lines.append(f"- **状态**: {test.status}")
        lines.append(f"- **表**: `{test.table_fqn}`")
        if test.column_name:
            lines.append(f"- **列**: `{test.column_name}`")
        if test.actual_value is not None:
            lines.append(f"- **实际值**: {test.actual_value}")
        if test.min_bound is not None:
            lines.append(f"- **下界**: {test.min_bound}")
        if test.max_bound is not None:
            lines.append(f"- **上界**: {test.max_bound}")
        if test.failure_message:
            lines.append(f"- **失败信息**: {test.failure_message}")
        lines.append("")

    # 血缘分析
    lines.append("---")
    lines.append("")
    lines.append("## 🔗 血缘影响分析")
    lines.append("")

    if lineage:
        lines.append(f"### 上游依赖 ({len(lineage.upstream_tables)} 张表)")
        for t in lineage.upstream_tables:
            lines.append(f"- `{t}`")
        if not lineage.upstream_tables:
            lines.append("- 无上游依赖数据")
        lines.append("")

        lines.append(f"### 下游影响 ({len(lineage.downstream_tables)} 张表)")
        for t in lineage.downstream_tables:
            lines.append(f"- `{t}`")
        if not lineage.downstream_tables:
            lines.append("- 无下游影响数据")
        lines.append("")

        if lineage.downstream_columns:
            lines.append("### 列级影响")
            for table, cols in lineage.downstream_columns.items():
                lines.append(f"- **{table}** → 受影响列: {', '.join(cols)}")
            lines.append("")

        if lineage.bi_reports:
            lines.append("### 受影响 BI 报表")
            for r in lineage.bi_reports:
                lines.append(f"- {r}")
            lines.append("")
    else:
        lines.append("> ⚠️ 血缘分析不可用")
        lines.append("")

    # LLM分析
    lines.append("---")
    lines.append("")
    lines.append("## 🤖 大模型分析建议")
    lines.append("")

    if rec:
        confidence_pct = round(rec.confidence * 100)
        lines.append(f"> **置信度**: {confidence_pct}%")
        lines.append("")
        lines.append("### 根因分析")
        lines.append(rec.root_cause_summary)
        lines.append("")
        lines.append("### 严重程度评估")
        lines.append(rec.severity_assessment)
        lines.append("")
        lines.append("### 业务影响")
        lines.append(rec.affected_business)
        lines.append("")
        lines.append("### 建议措施")
        for i, action in enumerate(rec.recommended_actions, 1):
            lines.append(f"{i}. {action}")
        lines.append("")
        lines.append("### 建议负责人")
        for owner in rec.suggested_owners:
            lines.append(f"- {owner}")
        lines.append("")
    else:
        lines.append("> ⚠️ LLM 分析不可用（干跑模式或 LLM 未配置）")
        lines.append("")

    # 时间线
    lines.append("---")
    lines.append("")
    lines.append("## ⏱️ 时间线")
    lines.append("")
    lines.append(f"- **告警接收**: {alert.received_at}")
    lines.append(f"- **分析生成**: {report.generated_at}")
    lines.append("")
    lines.append("---")
    lines.append(f"*由 om_alert 自动生成 | Batch: `{report.batch_id}`*")

    return "\n".join(lines)


def _severity_label(report: AlertReport) -> str:
    """严重级别 → 带 emoji 的标签"""
    labels = {
        "critical": "🔴 严重 (Critical)",
        "high": "🟠 高 (High)",
        "medium": "🟡 中 (Medium)",
        "low": "🟢 低 (Low)",
    }
    return labels.get(report.alert.severity, f"⚪ {report.alert.severity}")


# ==================== 输出函数 ====================

def format_to_json(report: AlertReport) -> dict[str, Any]:
    """将 AlertReport 序列化为 JSON 兼容字典"""
    return report.to_dict()


def format_to_markdown(report: AlertReport) -> str:
    """渲染 Markdown 报告（Jinja2 优先，降级为字符串模板）"""
    return _render_markdown(report, _severity_label(report))


def write_report(report: AlertReport, report_dir: str | Path,
                 dry_run: bool = True) -> Path:
    """
    原子写入报告文件（JSON + Markdown）。

    Args:
        report: 告警报告
        report_dir: 输出目录
        dry_run: 是否为干跑模式（只影响日志，不影响写入内容）

    Returns:
        写入的 JSON 报告文件路径
    """
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)

    base_name = f"alert_{report.batch_id[:8]}"

    # --- JSON 报告 (原子写入) ---
    json_path = report_dir / f"{base_name}.json"
    json_content = json.dumps(format_to_json(report), ensure_ascii=False, indent=2)
    _atomic_write(json_path, json_content)

    # --- Markdown 报告 ---
    md_path = report_dir / f"{base_name}.md"
    md_content = format_to_markdown(report)
    _atomic_write(md_path, md_content)

    print(f"[Reporter] JSON 报告: {json_path}")
    print(f"[Reporter] Markdown 报告: {md_path}")

    return json_path


def _atomic_write(filepath: Path, content: str) -> None:
    """
    原子写入文件。

    先写入 .tmp 文件，再用 os.replace 原子替换，
    避免写入过程中崩溃导致文件损坏。
    """
    tmp_path = filepath.with_suffix(filepath.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, filepath)
