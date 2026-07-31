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
