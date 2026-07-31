"""
核心处理管道。

编排完整的告警处理流程:
  评估严重性 → 查询血缘影响 → LLM 分析 → 生成报告

流程是线性的，低严重性的告警会跳过 LLM 分析以节省资源。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from om_alert.config import Settings
from om_alert.models import Alert, AlertReport
from om_alert.om_client import AlertOMClient
from om_alert.lineage_impact import analyze_impact
from om_alert.llm_analyzer import analyze_with_llm
from om_alert.reporter import write_report


async def run_pipeline(
    alert: Alert,
    settings: Settings,
    dry_run: bool = True,
) -> AlertReport:
    """
    执行告警处理管道。

    Args:
        alert: 告警事件 (webhook 或 polling 触发)
        settings: 全局配置
        dry_run: True 则跳过 LLM 调用（仅做血缘分析 + 规则建议）

    Returns:
        AlertReport — 完整的告警分析报告
    """
    print(f"\n{'='*60}")
    print(f"[Pipeline] 开始处理告警: {alert.alert_id}")
    print(f"[Pipeline] 源表: {alert.source_table_fqn}")
    print(f"[Pipeline] 失败测试: {len(alert.failed_tests)} 项")
    print(f"[Pipeline] 模式: {'干跑' if dry_run else '正式执行'}")
    print(f"{'='*60}\n")

    # 初始化 OM 客户端
    client = AlertOMClient(settings)

    # ==================== Step 1: 评估严重性 ====================
    # 严重性已在 alert_checker 或 webhook 解析时初步判定，
    # 这里可以基于表的重要程度做二次调整
    print(f"[Pipeline] Step 1/4: 严重性 = {alert.severity}")

    # ==================== Step 2: 血缘影响分析 ====================
    print(f"[Pipeline] Step 2/4: 查询血缘影响...")
    lineage = None
    if alert.severity != "low":
        try:
            lineage = analyze_impact(client, alert.source_table_fqn, settings.max_lineage_depth)
            print(f"[Pipeline]   上游: {len(lineage.upstream_tables)} 张表")
            print(f"[Pipeline]   下游: {len(lineage.downstream_tables)} 张表")
            print(f"[Pipeline]   BI报表: {len(lineage.bi_reports)} 份")
        except Exception as exc:
            print(f"[Pipeline] 血缘分析失败 (非阻塞): {exc}")
    else:
        print("[Pipeline]   严重性为 low，跳过血缘分析")

    # ==================== Step 3: LLM 分析 ====================
    print(f"[Pipeline] Step 3/4: LLM 分析...")
    recommendation = None

    if dry_run:
        # 干跑模式：不调用 LLM，只用规则生成 fallback 建议
        print("[Pipeline]   干跑模式，跳过 LLM 调用")
    elif alert.severity == "low":
        # 低严重性：跳过 LLM 以节省资源
        print("[Pipeline]   严重性为 low，跳过 LLM 调用")
    else:
        try:
            # 获取源表元数据作为 LLM 上下文
            table_details = client.get_table_details(alert.source_table_fqn)
            recommendation = await analyze_with_llm(
                alert=alert,
                lineage=lineage,
                table_details=table_details,
                settings=settings,
            )
        except Exception as exc:
            print(f"[Pipeline] LLM 分析失败 (非阻塞): {exc}")
            # 降级为 fallback
            from om_alert.llm_analyzer import _fallback_recommendation
            recommendation = _fallback_recommendation(alert, lineage)

    # ==================== Step 4: 生成报告 ====================
    print(f"[Pipeline] Step 4/4: 生成报告...")
    report = AlertReport(
        alert=alert,
        lineage=lineage,
        recommendation=recommendation,
        generated_at=datetime.now(timezone.utc).isoformat(),
        batch_id=str(uuid4()),
        dry_run=dry_run,
    )

    write_report(report, settings.report_dir, dry_run=dry_run)
    print(f"[Pipeline] ✅ 报告生成完成: {report.batch_id}\n")
    return report


def run_pipeline_sync(alert: Alert, settings: Settings,
                      dry_run: bool = True) -> AlertReport:
    """同步包装器，方便在不支持 asyncio 的场景下调用"""
    return asyncio.run(run_pipeline(alert, settings, dry_run))
