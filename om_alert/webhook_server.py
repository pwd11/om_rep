"""
Flask Webhook 服务。

接收 OpenMetadata 的质量告警 webhook 推送，
解析 payload 构建 Alert，触发完整分析管道。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from flask import Flask, request, jsonify

from om_alert.config import Settings
from om_alert.models import Alert, TestResult
from om_alert.pipeline import run_pipeline


def create_app(settings: Settings, dry_run: bool = True) -> Flask:
    """
    创建 Flask 应用实例。

    Args:
        settings: 全局配置
        dry_run: True 则不调用 LLM，仅做血缘分析

    Returns:
        Flask 应用，可直接 run()
    """
    app = Flask(__name__)

    @app.route("/webhook", methods=["POST"])
    def handle_webhook():
        """
        接收 OM webhook 通知。

        OM webhook payload 格式（示例）:
        {
            "eventType": "testCaseStatusUpdated",
            "entity": {
                "fullyQualifiedName": "...",
                "testCaseResult": { ... }
            }
        }
        """
        try:
            payload = request.get_json(force=True)
        except Exception:
            return jsonify({"status": "error", "message": "Invalid JSON"}), 400

        if payload is None:
            return jsonify({"status": "error", "message": "Empty payload"}), 400

        # DEBUG: 打印原始 webhook payload，排查数据结构差异
        import json as _json
        print("[Webhook] 收到 payload:")
        print(_json.dumps(payload, ensure_ascii=False, indent=2))

        # 解析 payload 为 Alert
        alert = _parse_webhook_payload(payload, settings)
        if alert is None:
            return jsonify({"status": "ignored", "reason": "Unrecognized event type"}), 200

        # 异步运行分析管道
        try:
            loop = asyncio.new_event_loop()
            report = loop.run_until_complete(
                run_pipeline(alert, settings, dry_run=dry_run)
            )
            loop.close()
            return jsonify({
                "status": "ok",
                "report_id": report.batch_id,
            }), 200
        except Exception as exc:
            print(f"[Webhook] 处理失败: {exc}")
            return jsonify({
                "status": "error",
                "message": str(exc),
            }), 500

    @app.route("/health", methods=["GET"])
    def health():
        """健康检查端点"""
        return jsonify({
            "status": "ok",
            "service": "om_alert",
            "mode": "dry_run" if dry_run else "apply",
        })

    return app


def _parse_webhook_payload(payload: dict, settings: Settings) -> Alert | None:
    """
    将 OM webhook JSON payload 解析为 Alert 模型。
    """
    import json as _json

    event_type = payload.get("eventType", "")
    print(f"[Webhook] eventType = {event_type!r}")
    if event_type not in ("testCaseStatusUpdated", "testSuiteStatusUpdated",
                          "entityCreated", "entityUpdated"):
        print("[Webhook] → 跳过: eventType 不在支持列表中")
        return None

    raw_entity = payload.get("entity")
    print(f"[Webhook] entity 类型 = {type(raw_entity).__name__}, 值 = {str(raw_entity)[:200]!r}")
    if not raw_entity:
        print("[Webhook] → 跳过: entity 为空")
        return None

    # ── 统一为 dict ──
    if isinstance(raw_entity, str):
        entity = {"fullyQualifiedName": raw_entity}
    elif isinstance(raw_entity, dict):
        entity = raw_entity
    else:
        print(f"[Webhook] → 跳过: 无法识别的 entity 类型: {type(raw_entity)}")
        return None

    print(f"[Webhook] entity keys: {list(entity.keys())}")

    # ── 从 payload 中提取变更详情 ──
    change = payload.get("changeDescription", {}) or {}

    # 提取表 FQN
    table_fqn = _resolve_table_fqn(entity)
    print(f"[Webhook] 解析到 table_fqn = {table_fqn!r}")

    # 测试结果: 优先从 entity.testCaseResult 取，其次从 payload.testResult 取
    test_result_data = entity.get("testCaseResult") or payload.get("testCaseResult") or {}
    status = str(test_result_data.get("testCaseStatus") or payload.get("status", "Unknown"))
    print(f"[Webhook] 测试状态 = {status!r}")

    # 构建 TestResult
    test_result = TestResult(
        test_case_name=entity.get("name") or payload.get("entityName", "unknown"),
        test_case_fqn=entity.get("fullyQualifiedName", ""),
        table_fqn=table_fqn,
        column_name=_resolve_column_name(entity),
        status=str(test_result_data.get("testCaseStatus") or payload.get("status", "Unknown")),
        executed_at=datetime.now(timezone.utc).isoformat(),
        failure_message=str(test_result_data.get("result") or change.get("description", "") or ""),
    )

    # 只对失败的测试产生告警
    print(f"[Webhook] is_failed = {test_result.is_failed()}")
    if not test_result.is_failed():
        print("[Webhook] → 跳过: 测试状态不是 Failed")
        return None

    alert = Alert(
        source="webhook",
        source_table_fqn=table_fqn,
        failed_tests=[test_result],
    )
    alert.severity = _evaluate_single_test_severity(test_result)
    return alert


def _resolve_table_fqn(entity: dict) -> str:
    """
    从 OM entity 中解析表 FQN。

    entityLink 格式: <#E::table::fqn::column::colName> 或 <#E::table::fqn>
    """
    entity_link = entity.get("entityLink", "")
    # 按 :: 分割，取 table:: 后面的部分直到遇到 ::column:: 或结尾
    if "::table::" in entity_link:
        parts = entity_link.split("::")
        try:
            idx = parts.index("table")
            if idx + 1 < len(parts):
                fqn = parts[idx + 1]
                # 如果后面还有 ::column::，截断在这里
                if "::column::" in entity_link:
                    col_idx = parts.index("column", idx)
                    fqn = parts[idx + 1]
                    # 实际上 fqn 在 column 之前的段
                return fqn
        except (ValueError, IndexError):
            pass

    # Fallback: 从 fullyQualifiedName 推断
    fqn = entity.get("fullyQualifiedName", "")
    return fqn


def _resolve_column_name(entity: dict) -> str | None:
    """
    从 entityLink 中提取列名。

    entityLink 格式: <#E::table::fqn::column::colName>
    """
    entity_link = entity.get("entityLink", "")
    if "::column::" in entity_link:
        parts = entity_link.split("::")
        try:
            idx = parts.index("column")
            if idx + 1 < len(parts):
                # 列名可能带尾随的 >
                col = parts[idx + 1]
                return col.rstrip(">")
        except (ValueError, IndexError):
            pass
    return None


def _evaluate_single_test_severity(test: TestResult) -> str:
    """根据单个测试的类型判定严重性"""
    test_type = test.test_case_fqn.lower()
    if "rowcount" in test_type or "rowinserted" in test_type:
        return "critical"
    elif "missingcount" in test_type or "notnull" in test_type:
        return "high"
    elif "between" in test_type:
        return "medium"
    return "medium"
