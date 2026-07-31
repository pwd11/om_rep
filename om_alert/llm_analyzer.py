"""
大模型分析器。

支持两种 LLM 调用方式:
  1. internal — 内部 AI 网关 (URL params 认证, 参考 llm.py)
  2. openai   — 标准 OpenAI API 格式 (Bearer token 认证)

优雅降级: LLM 不可用时自动 fallback 为规则生成的建议。
"""
from __future__ import annotations

from om_alert.config import Settings
from om_alert.models import Alert, LineageGraph, LLMRecommendation, TestResult


# ==================== Prompt 模板字符串（供 LangChain 或降级方案使用） ====================

_SYSTEM_PROMPT = """你是一个数据质量告警分析师，服务于金融数据仓库团队。

你的任务是：
1. 根据告警信息分析数据异常的根因
2. 结合血缘关系评估业务影响范围
3. 给出具体可操作的修复建议和负责人建议

输出语言：中文。保持专业、简洁、可操作。
如果无法确定根因，请诚实说明并给出排查方向。"""

_HUMAN_PROMPT_TEMPLATE = """
## 告警信息
- 表名: {table_fqn}
- 表描述: {table_description}
- 告警严重级别: {severity}
- 失败测试:
{test_details}

## 表结构
{column_info}

## 血缘影响分析
- 上游源表（告警可能源自这些表）:
  {upstream_tables}

- 下游受影响的表（告警会影响这些表）:
  {downstream_tables}

- 列级影响映射:
  {column_impact}

- 受影响的业务报表:
  {bi_reports}

请分析并输出结构化结果。"""


# ==================== 格式化辅助函数 ====================

def _format_test_details(failed_tests: list[TestResult]) -> str:
    """将失败测试列表格式化为可读文本"""
    lines = []
    for i, test in enumerate(failed_tests, 1):
        lines.append(f"  {i}. {test.test_case_name}")
        lines.append(f"     状态: {test.status}")
        if test.column_name:
            lines.append(f"     列: {test.column_name}")
        if test.actual_value is not None:
            lines.append(f"     实际值: {test.actual_value}")
        if test.min_bound is not None:
            lines.append(f"     下界: {test.min_bound}")
        if test.max_bound is not None:
            lines.append(f"     上界: {test.max_bound}")
        if test.failure_message:
            lines.append(f"     失败信息: {test.failure_message}")
    return "\n".join(lines) if lines else "  无"


def _format_column_info(table_details: dict) -> str:
    """将表结构信息格式化为可读文本"""
    columns = table_details.get("columns", [])
    if not columns:
        return "  表结构信息不可用"

    lines = []
    for col in columns:
        desc = col.get("description", "") or ""
        lines.append(f"  - {col['name']} ({col['data_type']}): {desc}")
    return "\n".join(lines)


def _format_column_impact(downstream_columns: dict) -> str:
    """格式化列级影响映射"""
    if not downstream_columns:
        return "  无列级影响数据"
    lines = []
    for table, cols in downstream_columns.items():
        lines.append(f"  - {table}: 受影响列: {', '.join(cols)}")
    return "\n".join(lines)


# ==================== Fallback 建议生成 ====================

def _fallback_recommendation(alert: Alert, lineage: LineageGraph | None) -> LLMRecommendation:
    """
    LLM 不可用时的降级建议。

    基于简单的规则模板生成基础分析，确保管道不中断。
    """
    severity = alert.severity
    table = alert.source_table_fqn

    actions = []
    for test in alert.failed_tests:
        test_type = test.test_case_fqn.lower()
        if "rowcount" in test_type:
            actions.append(f"检查表 {table} 的数据源是否正常同步，确认上游ETL任务是否成功")
        elif "missingcount" in test_type or "notnull" in test_type:
            actions.append(f"排查列 {test.column_name or '未知'} 的空值来源，检查源数据和ETL逻辑")
        elif "between" in test_type:
            actions.append(f"检查列 {test.column_name or '未知'} 的异常值，确认业务逻辑是否正确")

    if not actions:
        actions.append(f"查看 {table} 的数据质量详情，联系数据 owner 排查")

    # 根据血缘补充建议
    if lineage and lineage.downstream_tables:
        actions.append(f"通知下游表的owner检查数据一致性: {', '.join(lineage.downstream_tables[:3])}")

    if lineage and lineage.bi_reports:
        actions.append(f"暂停或标记受影响的BI报表: {', '.join(lineage.bi_reports)}")

    return LLMRecommendation(
        root_cause_summary=f"表 {table} 的数据质量检查失败 ({severity}级别)，共{len(alert.failed_tests)}项测试未通过",
        severity_assessment={
            "critical": "严重 - 核心数据完整性受损，可能影响关键报表",
            "high": "较高 - 数据质量异常，需要尽快处理",
            "medium": "中等 - 存在异常但可能不影响核心业务",
            "low": "低 - 轻微异常，建议关注",
        }.get(severity, "未知"),
        affected_business=f"影响{len(lineage.downstream_tables) if lineage else 0}张下游表, {len(lineage.bi_reports) if lineage else 0}份BI报表",
        recommended_actions=actions,
        suggested_owners=["数据平台团队"],
        confidence=0.0,  # fallback 建议置信度为 0
    )


# ==================== 主分析函数 ====================

def _build_prompt_text(
    alert: Alert,
    lineage: LineageGraph | None,
    table_details: dict,
) -> str:
    """构建发送给 LLM 的完整 prompt 文本"""
    upstream = "\n".join(f"  - {t}" for t in (lineage.upstream_tables if lineage else [])) or "  无"
    downstream = "\n".join(f"  - {t}" for t in (lineage.downstream_tables if lineage else [])) or "  无"

    human_prompt = _HUMAN_PROMPT_TEMPLATE.format(
        table_fqn=alert.source_table_fqn,
        table_description=table_details.get("description", "无描述"),
        severity=alert.severity,
        test_details=_format_test_details(alert.failed_tests),
        column_info=_format_column_info(table_details),
        upstream_tables=upstream,
        downstream_tables=downstream,
        column_impact=_format_column_impact(lineage.downstream_columns if lineage else {}),
        bi_reports="\n".join(f"  - {r}" for r in (lineage.bi_reports if lineage else [])) or "  无",
    )

    return (
        f"{_SYSTEM_PROMPT}\n\n"
        f"{human_prompt}\n\n"
        f"请以 JSON 格式输出分析结果，格式如下:\n"
        f'{{"root_cause_summary": "根因摘要", "severity_assessment": "严重程度", '
        f'"affected_business": "业务影响", "recommended_actions": ["措施1", "措施2"], '
        f'"suggested_owners": ["负责人1"], "confidence": 0.8}}'
    )


def _parse_llm_json_response(response_text: str) -> LLMRecommendation:
    """
    从 LLM 原始文本响应中提取 JSON 并解析为 LLMRecommendation。
    支持纯 JSON、Markdown 代码块包裹的 JSON、嵌套在文本中的 JSON。
    """
    import json

    text = response_text.strip()

    # 提取 Markdown 代码块中的 JSON
    if "```json" in text:
        start = text.index("```json") + 7
        end = text.index("```", start) if "```" in text[start:] else len(text)
        text = text[start:end].strip()
    elif "```" in text:
        start = text.index("```") + 3
        end = text.index("```", start) if "```" in text[start:] else len(text)
        text = text[start:end].strip()

    # 找到 JSON 对象的起止位置
    if text.startswith("{"):
        depth = 0
        end = 0
        for i, ch in enumerate(text):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end > 0:
            text = text[:end]

    data = json.loads(text)
    return LLMRecommendation.from_dict(data)


async def _call_llm_http(
    alert: Alert,
    lineage: LineageGraph | None,
    table_details: dict,
    settings: Settings,
) -> LLMRecommendation:
    """标准 OpenAI API 格式调用（Bearer token 认证）"""
    import json
    import httpx

    prompt_text = _build_prompt_text(alert, lineage, table_details)

    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": settings.llm_temperature,
    }

    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{settings.llm_base_url}/chat/completions",
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()

    content = data["choices"][0]["message"]["content"]
    return _parse_llm_json_response(content)

async def _call_llm_internal(
    alert: Alert,
    lineage: LineageGraph | None,
    table_details: dict,
    settings: Settings,
) -> LLMRecommendation:
    """使用内部 AI 网关调用 LLM（URL params 认证，参考 llm.py）"""
    import json
    import httpx
    from uuid import uuid4

    prompt_text = _build_prompt_text(alert, lineage, table_details)
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": prompt_text},
    ]

    payload: dict = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": settings.llm_temperature,
        "reasoning_effort": settings.llm_reasoning_effort,
        "thinking": {"type": "enabled"} if settings.llm_enable_thinking else {"type": "disabled"},
    }

    params = {
        "useriden": settings.llm_useriden,
        "reqid": uuid4().hex,
        "pwd": settings.llm_pwd,
        "project": settings.llm_project,
        "module": settings.llm_module,
        "function": settings.llm_function,
        "real_request": "1",
    }

    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            settings.llm_api_url,
            params=params,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()

    content = data["choices"][0]["message"]["content"]
    return _parse_llm_json_response(content)


async def analyze_with_llm(
    alert: Alert,
    lineage: LineageGraph | None,
    table_details: dict,
    settings: Settings,
) -> LLMRecommendation:
    """
    调用 LLM 进行告警分析。

    调用策略（优先级从高到低）:
      1. internal — 内部 AI 网关 (llm.py 方式, URL params 认证)
      2. openai  — 标准 OpenAI API 格式 (Bearer token 认证)
      3. Fallback — 规则生成建议 (零依赖兜底)

    Args:
        alert: 告警事件
        lineage: 血缘影响分析结果
        table_details: 源表的元数据信息
        settings: 全局配置

    Returns:
        LLMRecommendation — LLM 生成的结构化建议。
        如果 LLM 不可用则返回 fallback 建议。
    """
    # 按 api_type 选择调用方式
    if settings.llm_api_type == "internal":
        api_label = f"{settings.llm_model} @ {settings.llm_api_url}"
    else:
        api_label = f"{settings.llm_model} @ {settings.llm_base_url}"

    try:
        if settings.llm_api_type == "internal":
            print(f"[LLMAnalyzer] 内部网关调用: {api_label}")
            result = await _call_llm_internal(alert, lineage, table_details, settings)
        elif settings.llm_base_url and settings.llm_model:
            print(f"[LLMAnalyzer] OpenAI 调用: {api_label}")
            result = await _call_llm_http(alert, lineage, table_details, settings)
        else:
            print("[LLMAnalyzer] LLM 未配置，使用 fallback 建议")
            return _fallback_recommendation(alert, lineage)

        print(f"[LLMAnalyzer] 分析完成, 置信度: {result.confidence}")
        return result

    except Exception as exc:
        print(f"[LLMAnalyzer] LLM 调用失败: {exc}")

    # Fallback
    print("[LLMAnalyzer] 降级为 fallback 建议")
    return _fallback_recommendation(alert, lineage)
