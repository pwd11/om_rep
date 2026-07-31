"""
CLI 入口 — 智能数据预警代理。

用法:
    # 创建数据质量测试用例 (通过 MCP)
    python -m om_alert.main --setup-tests

    # 轮询模式 — 检查测试结果并生产告警报告
    python -m om_alert.main --mode poll --dry-run
    python -m om_alert.main --mode poll --apply

    # Webhook 模式 — 启动 Flask 服务接收 OM webhook
    python -m om_alert.main --mode webhook --apply
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# 确保 om_alert 包在 sys.path 中
_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

from om_alert.config import Settings
from om_alert.om_client import AlertOMClient
from om_alert.alert_checker import check_all_tables
from om_alert.pipeline import run_pipeline
from om_alert.models import Alert


def arguments() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="om_alert — 基于 OpenMetadata 的智能数据预警平台",
    )

    # 运行模式
    parser.add_argument(
        "--mode", choices=["poll", "webhook"], default="poll",
        help="运行模式: poll (轮询检查, 默认) / webhook (启动 HTTP 服务)",
    )

    # 安全标志 — 与 lineage 工程保持一致的 --dry-run / --apply 习惯
    safety = parser.add_mutually_exclusive_group()
    safety.add_argument(
        "--apply", action="store_true",
        help="正式执行，启用 LLM 分析",
    )
    safety.add_argument(
        "--dry-run", action="store_true",
        help="干跑模式，仅检测和血缘分析，不调用 LLM (默认)",
    )

    # 路径参数
    parser.add_argument(
        "--monitor-config", type=Path,
        help="监控配置文件路径 (默认 monitor_config.json)",
    )

    # 测试用例初始化
    parser.add_argument(
        "--setup-tests", action="store_true",
        help="一键创建监控配置中声明的所有数据质量测试用例",
    )

    return parser.parse_args()


async def main_async() -> int:
    """异步主函数"""
    args = arguments()
    settings = Settings.from_env()

    # 确定是否为干跑模式：--apply 显式关闭, 其他情况默认干跑
    dry_run = not args.apply

    # 确定监控配置文件路径
    monitor_config = str(
        args.monitor_config or Path(__file__).parent / settings.monitor_config_path
    )

    # ==================== --setup-tests: 测试用例创建模式 ====================
    if args.setup_tests:
        print("=" * 60)
        print("[Main] 测试用例创建模式")
        print(f"[Main] 配置文件: {monitor_config}")
        print(f"[Main] 干跑: {dry_run}")
        print("=" * 60)

        from om_alert.test_manager import collect_test_specs, generate_setup_report

        # 收集所有测试规格
        specs = collect_test_specs(monitor_config)
        print(f"[Main] 共 {len(specs)} 条测试规格待创建")

        if dry_run:
            # 干跑模式：仅展示规格，不实际创建
            import json
            print(json.dumps(specs, ensure_ascii=False, indent=2))
            print("[Main] 干跑模式 — 未实际创建测试用例。使用 --apply 执行创建。")
            return 1

        # 实际创建测试用例
        # NOTE: MCP create_test_case 是同步调用，
        # 在 Claude Code 环境中可通过 mcp__openmetadata__create_test_case 调用。
        # 这里先生成规格，实际的 MCP 调用由专门的 --setup-tests-mcp 脚本处理。
        results = []
        for spec in specs:
            results.append({
                "spec": spec,
                "success": False,
                "message": "需要通过 MCP 工具创建 (mcp__openmetadata__create_test_case)。"
                         "请使用 Claude Code 环境中的 MCP 接口执行。",
            })

        report_path = generate_setup_report(specs, results, settings.report_dir)
        print(f"[Main] 规格报告: {report_path}")
        print("[Main] 请在 Claude Code 中通过 MCP 工具逐一创建测试用例。")
        return 0

    # ==================== Webhook 模式 ====================
    if args.mode == "webhook":
        from om_alert.webhook_server import create_app

        print("=" * 60)
        print("[Main] Webhook 模式 — 启动 HTTP 服务")
        print(f"[Main] 地址: {settings.webhook_host}:{settings.webhook_port}")
        print(f"[Main] 干跑: {dry_run}")
        print("=" * 60)

        app = create_app(settings, dry_run=dry_run)
        # Flask 是同步的，直接 run
        app.run(
            host=settings.webhook_host,
            port=settings.webhook_port,
            debug=False,
        )
        return 0

    # ==================== Poll 模式 (默认) ====================
    print("=" * 60)
    print("[Main] 轮询模式 — 检查数据质量")
    print(f"[Main] 配置文件: {monitor_config}")
    print(f"[Main] 干跑: {dry_run}")
    print("=" * 60)

    # 初始化 OM 客户端
    client = AlertOMClient(settings)

    # 检查所有监控表
    alerts = check_all_tables(client, monitor_config)

    if not alerts:
        print("[Main] ✅ 所有监控表测试正常，无告警")
        return 0

    print(f"\n[Main] ⚠️ 发现 {len(alerts)} 条告警，开始分析...")

    # 逐条处理告警
    for i, alert in enumerate(alerts, 1):
        print(f"\n[Main] 处理告警 {i}/{len(alerts)}: {alert.source_table_fqn}")
        await run_pipeline(alert, settings, dry_run=dry_run) #并发

    print(f"\n[Main] ✅ 所有告警处理完成")
    return 0


def main() -> int:
    """同步入口"""
    return asyncio.run(main_async())


if __name__ == "__main__":
    raise SystemExit(main())
