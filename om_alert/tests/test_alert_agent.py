"""
om_alert 单元测试。

测试数据模型序列化、严重性评估、血缘影响分析、报告生成。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

# 确保包可导入
_PARENT = Path(__file__).resolve().parent.parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))


class TestModels(unittest.TestCase):
    """测试数据模型"""

    def test_test_result_serialization(self):
        """TestResult 序列化/反序列化"""
        from om_alert.models import TestResult

        tr = TestResult(
            test_case_name="test_row_count",
            test_case_fqn="hive-test.default.test_suite.test_row_count",
            table_fqn="hive-test.default.youxin_dw.my_table",
            status="Failed",
            failure_message="Row count below minimum",
            actual_value=0,
            min_bound=100,
            max_bound=100000,
        )

        # 序列化
        d = tr.to_dict()
        self.assertEqual(d["status"], "Failed")
        self.assertEqual(d["actual_value"], 0)

        # 反序列化
        tr2 = TestResult(**d)
        self.assertEqual(tr2.test_case_name, tr.test_case_name)
        self.assertEqual(tr2.is_failed(), True)

    def test_alert_serialization(self):
        """Alert 序列化/反序列化"""
        from om_alert.models import Alert, TestResult

        alert = Alert(
            source="polling",
            source_table_fqn="hive-test.default.youxin_dw.my_table",
            failed_tests=[
                TestResult(
                    test_case_name="test_1",
                    test_case_fqn="fqn.test_1",
                    table_fqn="hive-test.default.youxin_dw.my_table",
                    status="Failed",
                    failure_message="error",
                )
            ],
            severity="high",
        )

        d = alert.to_dict()
        alert2 = Alert.from_dict(d)
        self.assertEqual(alert2.severity, "high")
        self.assertEqual(len(alert2.failed_tests), 1)

    def test_llm_recommendation_defaults(self):
        """LLMRecommendation 默认值"""
        from om_alert.models import LLMRecommendation

        rec = LLMRecommendation()
        self.assertEqual(rec.confidence, 0.0)
        self.assertEqual(rec.recommended_actions, [])

    def test_alert_report_serialization(self):
        """AlertReport 完整序列化"""
        from om_alert.models import Alert, AlertReport, TestResult

        alert = Alert(
            source="polling",
            source_table_fqn="hive-test.default.youxin_dw.my_table",
            severity="medium",
            failed_tests=[
                TestResult(
                    test_case_name="t1", test_case_fqn="fqn.t1",
                    table_fqn="hive-test.default.youxin_dw.my_table",
                    status="Success"
                )
            ],
        )

        report = AlertReport(alert=alert, dry_run=True)
        d = report.to_dict()
        self.assertEqual(d["dry_run"], True)
        self.assertIsNotNone(d["batch_id"])


class TestSeverityEvaluation(unittest.TestCase):
    """测试严重性评估逻辑"""

    def test_row_count_is_critical(self):
        """行数测试失败应为 critical"""
        from om_alert.alert_checker import _evaluate_severity
        from om_alert.models import TestResult

        tests = [
            TestResult(
                test_case_name="row_count",
                test_case_fqn="fqn.tableRowCountToBeBetween",
                table_fqn="hive-test.default.youxin_dw.my_table",
                status="Failed",
            )
        ]
        self.assertEqual(_evaluate_severity(tests), "critical")

    def test_null_check_is_high(self):
        """空值检查失败应为 high"""
        from om_alert.alert_checker import _evaluate_severity
        from om_alert.models import TestResult

        tests = [
            TestResult(
                test_case_name="null_check",
                test_case_fqn="fqn.columnValuesMissingCount",
                table_fqn="hive-test.default.youxin_dw.my_table",
                status="Failed",
            )
        ]
        self.assertEqual(_evaluate_severity(tests), "high")

    def test_multiple_failures_escalate(self):
        """多测试同时失败应升级"""
        from om_alert.alert_checker import _evaluate_severity
        from om_alert.models import TestResult

        tests = [
            TestResult(
                test_case_name=f"test_{i}",
                test_case_fqn="fqn.columnValuesToBeBetween",
                table_fqn="hive-test.default.youxin_dw.my_table",
                status="Failed",
            )
            for i in range(3)
        ]
        self.assertEqual(_evaluate_severity(tests), "high")  # medium 升级为 high


class TestReporter(unittest.TestCase):
    """测试报告生成"""

    def test_json_report_generation(self):
        """JSON 报告生成"""
        from om_alert.models import Alert, AlertReport, TestResult
        from om_alert.reporter import format_to_json

        alert = Alert(
            source="polling",
            source_table_fqn="hive-test.default.youxin_dw.my_table",
            severity="low",
            failed_tests=[],
        )
        report = AlertReport(alert=alert, dry_run=True)
        d = format_to_json(report)
        self.assertIn("alert", d)

    def test_markdown_report_generation(self):
        """Markdown 报告生成"""
        from om_alert.models import Alert, AlertReport, TestResult
        from om_alert.reporter import format_to_markdown

        alert = Alert(
            source="polling",
            source_table_fqn="hive-test.default.youxin_dw.my_table",
            severity="low",
            failed_tests=[],
        )
        report = AlertReport(alert=alert, dry_run=True)
        md = format_to_markdown(report)
        self.assertIn("数据质量告警报告", md)
        self.assertIn(report.batch_id, md)

    def test_atomic_write(self):
        """原子写入测试"""
        from om_alert.models import Alert, AlertReport
        from om_alert.reporter import write_report

        alert = Alert(
            source="polling",
            source_table_fqn="hive-test.default.youxin_dw.my_table",
            severity="low",
            failed_tests=[],
        )
        report = AlertReport(alert=alert, dry_run=True)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_report(report, tmpdir, dry_run=True)
            self.assertTrue(path.exists())
            # 确认 JSON 文件内容正确
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["alert"]["source_table_fqn"], alert.source_table_fqn)

            # 确认 Markdown 文件也存在
            md_path = Path(tmpdir) / f"alert_{report.batch_id[:8]}.md"
            self.assertTrue(md_path.exists())


class TestTestManager(unittest.TestCase):
    """测试用例管理器测试"""

    def test_build_test_case_params(self):
        """build_test_case_params 参数构建"""
        from om_alert.test_manager import build_test_case_params

        table_entry = {"fqn": "hive-test.default.youxin_dw.my_table"}
        test_spec = {
            "type": "tableRowCountToBeBetween",
            "entity_type": "TABLE",
            "params": {"minValue": 1, "maxValue": 100000},
            "description": "Row count check",
        }

        params = build_test_case_params(table_entry, test_spec)
        self.assertEqual(params["fqn"], table_entry["fqn"])
        self.assertEqual(params["testDefinitionName"], "tableRowCountToBeBetween")
        self.assertEqual(len(params["parameterValues"]), 2)

    def test_collect_test_specs(self):
        """从 monitor_config 收集测试规格"""
        from om_alert.test_manager import collect_test_specs

        config_path = Path(__file__).parent.parent / "monitor_config.json"
        if config_path.exists():
            specs = collect_test_specs(str(config_path))
            self.assertGreater(len(specs), 0)
            for spec in specs:
                self.assertIn("name", spec)
                self.assertIn("fqn", spec)
                self.assertIn("testDefinitionName", spec)


class TestLineageImpact(unittest.TestCase):
    """血缘影响分析测试"""

    def test_bi_report_matching(self):
        """BI报表匹配"""
        from om_alert.lineage_impact import _find_bi_reports

        reports = _find_bi_reports([
            "hive-test.default.youxin_dw.dw_fact_margin_asset_detail_sday",
        ])
        self.assertGreater(len(reports), 0)
        self.assertTrue(any("FAD001" in r for r in reports))

    def test_empty_downstream(self):
        """空下游表不报错"""
        from om_alert.lineage_impact import _find_bi_reports
        reports = _find_bi_reports([])
        self.assertEqual(reports, [])

    def test_column_impact_tracing(self):
        """列级影响追溯"""
        from om_alert.lineage_impact import _trace_column_impact

        edges = [{
            "columns_lineage": [
                {"to_column": "hive-test.default.youxin_dw.target_table.column_a"},
                {"to_column": "hive-test.default.youxin_dw.target_table.column_b"},
            ]
        }]
        impact = _trace_column_impact(edges, "root")
        self.assertIn("hive-test.default.youxin_dw.target_table", impact)
        self.assertEqual(len(impact["hive-test.default.youxin_dw.target_table"]), 2)


if __name__ == "__main__":
    unittest.main()
