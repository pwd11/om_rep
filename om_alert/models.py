"""
领域数据模型。

使用 dataclass + to_dict/from_dict 序列化模式（与 lineage/models.py 保持一致）。
后续可切换到 Pydantic BaseModel 以兼容 LangChain 的 with_structured_output()。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


# ==================== 测试结果与告警 ====================

@dataclass
class TestResult:
    """单个数据质量测试用例的执行结果"""
    test_case_name: str                                       # 测试用例名称
    test_case_fqn: str                                        # 测试用例全限定名
    table_fqn: str                                            # 被测试的表 FQN
    column_name: str | None = None                            # 被测试的列名（表级测试则为 None）
    status: str = "Unknown"                                   # Success / Failed / Aborted
    executed_at: str = ""                                     # 执行时间 ISO 8601
    failure_message: str | None = None                        # 失败原因描述
    actual_value: float | None = None                         # 实际观测值
    min_bound: float | None = None                            # 阈值下界
    max_bound: float | None = None                            # 阈值上界

    def is_failed(self) -> bool:
        """判断测试是否失败"""
        return self.status in ("Failed", "failed", "FAILED")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TestResult":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Alert:
    """一次告警事件，可能包含多个测试失败"""
    source: str = "polling"                                   # 触发来源: webhook / polling
    source_table_fqn: str = ""                                # 告警源表 FQN
    failed_tests: list[TestResult] = field(default_factory=list)
    severity: str = "unknown"                                 # critical / high / medium / low
    alert_id: str = field(default_factory=lambda: str(uuid4()))
    received_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["failed_tests"] = [t.to_dict() for t in self.failed_tests]
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Alert":
        tests_data = data.pop("failed_tests", [])
        alert = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        alert.failed_tests = [TestResult.from_dict(t) for t in tests_data]
        return alert


# ==================== 血缘分析 ====================

@dataclass
class LineageGraph:
    """血缘影响分析结果"""
    root_fqn: str = ""                                        # 根节点（告警源表）
    upstream_tables: list[str] = field(default_factory=list)  # 上游依赖表列表
    downstream_tables: list[str] = field(default_factory=list)# 下游受影响表列表
    downstream_columns: dict[str, list[str]] = field(
        default_factory=dict
    )                                                         # 下游表 → 受影响列名映射
    bi_reports: list[str] = field(default_factory=list)       # 受影响的 BI 报表
    impact_depth: int = 0                                     # 影响层级深度

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LineageGraph":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ==================== LLM 分析输出 ====================

@dataclass
class LLMRecommendation:
    """
    大模型分析建议（结构化输出）。

    后续与 LangChain with_structured_output() 集成时，
    可切换为 Pydantic BaseModel。
    """
    root_cause_summary: str = ""                              # 根因摘要
    severity_assessment: str = ""                             # 严重程度评估
    affected_business: str = ""                               # 业务影响描述
    recommended_actions: list[str] = field(default_factory=list)    # 建议修复措施
    suggested_owners: list[str] = field(default_factory=list)       # 建议负责人/团队
    confidence: float = 0.0                                   # LLM 自评置信度 (0-1)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LLMRecommendation":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ==================== 最终报告 ====================

@dataclass
class AlertReport:
    """一次完整的告警处理报告"""
    alert: Alert                                              # 告警信息
    lineage: LineageGraph | None = None                       # 血缘影响分析
    recommendation: LLMRecommendation | None = None           # LLM 分析建议
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    batch_id: str = field(default_factory=lambda: str(uuid4()))
    dry_run: bool = True                                      # 是否为干跑模式

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert": self.alert.to_dict(),
            "lineage": self.lineage.to_dict() if self.lineage else None,
            "recommendation": self.recommendation.to_dict() if self.recommendation else None,
            "generated_at": self.generated_at,
            "batch_id": self.batch_id,
            "dry_run": self.dry_run,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AlertReport":
        alert_data = data.get("alert", {})
        lineage_data = data.get("lineage")
        rec_data = data.get("recommendation")

        return cls(
            alert=Alert.from_dict(alert_data) if alert_data else Alert(),
            lineage=LineageGraph.from_dict(lineage_data) if lineage_data else None,
            recommendation=LLMRecommendation.from_dict(rec_data) if rec_data else None,
            generated_at=data.get("generated_at", ""),
            batch_id=data.get("batch_id", ""),
            dry_run=data.get("dry_run", True),
        )
