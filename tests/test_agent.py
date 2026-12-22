from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from app import agent, agent_memory
from app.rules import Finding, StoreRisk


def _risk() -> StoreRisk:
    return StoreRisk(
        store_id=1,
        store_name="奶茶门店杭州西湖店",
        report_date=date(2026, 12, 5),
        score=100,
        level="severe",
        findings=[
            Finding("temperature_high", "high", "冰箱温度持续超过 8°C", "02:10–03:05 连续 55 分钟最高 9.8°C", {})
        ],
        suggestions=["立即停用相关批次"],
        store_code="GM001",
        region="华东-浙江-杭州-西湖",
        handling_status="verified",
        handling_note="已检查制冷设备并完成温度复测，区域经理已复核闭环",
        handler_name="张店长",
        handled_at=datetime(2026, 12, 5, 16, 0),
    )


def _config(root: Path, enabled: bool = True) -> dict[str, object]:
    return {
        "enabled": enabled,
        "configured": enabled,
        "model": "gpt-5.2-codex",
        "timeout_seconds": 60,
        "codex_bin": str(root / "codex"),
        "workspace": str(root / "workspace"),
        "schema_path": str(root / "workspace" / "contracts" / "push-insight.schema.json"),
        "memory_dir": str(root / "runtime" / "memory"),
        "task_dir": str(root / "workspace" / "runtime" / "tasks"),
        "sandbox": "read-only",
        "source": "test",
    }


class AgentRuntimeTest(unittest.TestCase):
    def setUp(self) -> None:
        agent.clear_cache()

    def test_fallback_analysis_summarizes_findings_and_complaints(self) -> None:
        analysis = agent.fallback_analysis_from_findings(
            [{"rule": "temperature_high", "title": "冰箱温度超标", "detail": "连续 55 分钟超过 8°C"}],
            [{"complaint_type": "发酸", "count": 2, "summary": "顾客反馈饮品发酸"}],
        )

        self.assertIn("冰箱温度超标", analysis)
        self.assertIn("投诉 2 条", analysis)
        self.assertIn("顾客反馈饮品发酸", analysis)

    def test_disabled_agent_uses_rule_fallback(self) -> None:
        complaints = {
            1: [
                {
                    "complaint_type": "发酸",
                    "count": 2,
                    "refund_amount": 36.0,
                    "batch_id": "B001",
                    "summary": "顾客反馈饮品有明显酸味",
                }
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            config = _config(Path(tmp), enabled=False)
            with (
                patch("app.agent.settings.get_agent_config", return_value=config),
                patch("app.agent._load_complaints", return_value=complaints),
            ):
                insight = agent.enrich(object(), [_risk()], date(2026, 12, 5), kind="daily", region="杭州西湖区")

        self.assertEqual(insight.source, "fallback")
        self.assertEqual(insight.complaint_count, 2)
        self.assertIn("昨日售后投诉 2 条", insight.complaint_summary)
        self.assertIn("已闭环 1 家", insight.region_summary)
        self.assertEqual(insight.advice_by_store[1], ["立即停用相关批次"])

        task = agent.build_task([_risk()], complaints, date(2026, 12, 5), "daily", "杭州西湖区")
        self.assertEqual(task["stores"][0]["handling"]["status"], "verified")
        self.assertEqual(task["stores"][0]["handling"]["handler_name"], "张店长")

    def test_stored_insight_uses_persisted_ai_without_model_call(self) -> None:
        complaints = {1: []}
        rows = [
            {
                "store_id": 1,
                "ai_source": "ai",
                "ai_analysis": "冷链温控异常，需要立即停用并复核。",
                "ai_suggestions": json.dumps(["立即停用相关批次", "两个小时内心回复测"], ensure_ascii=False),
            }
        ]
        with (
            patch("app.agent._load_complaints", return_value=complaints),
            patch("app.agent.db.fetch_all", return_value=rows),
            patch("app.agent.run_codex_task") as run,
        ):
            insight = agent.stored_insight(
                object(),
                [_risk()],
                date(2026, 12, 5),
                kind="daily",
                region="杭州西湖区",
            )

        self.assertEqual(insight.source, "ai")
        self.assertEqual(insight.analysis_by_store[1], "冷链温控异常，需要立即停用并复核。")
        self.assertEqual(insight.advice_by_store[1], ["立即停用相关批次", "两个小时内心回复测"])
        self.assertIn("杭州西湖区共 1 家门店", insight.region_summary)
        run.assert_not_called()

    def test_codex_result_overrides_advice_and_records_memory(self) -> None:
        complaints = {
            1: [
                {
                    "complaint_type": "异物",
                    "count": 1,
                    "refund_amount": 30.0,
                    "batch_id": "",
                    "summary": "顾客反馈杯中存在异物",
                }
            ]
        }
        payload = {
            "region_summary": "区域存在严重冷链异常，需要优先处置。",
            "complaint_summary": "今日 1 条异物投诉，建议回访顾客并复核封口流程。",
            "stores": [{"store_id": 1, "advice": ["封存相关批次", "回访投诉顾客并留存记录"]}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            config = _config(Path(tmp))
            with (
                patch("app.agent.settings.get_agent_config", return_value=config),
                patch("app.agent._load_complaints", return_value=complaints),
                patch("app.agent.run_codex_task", return_value=payload) as run,
            ):
                insight = agent.enrich(object(), [_risk()], date(2026, 12, 5), kind="daily", region="杭州西湖区")

            memories = agent_memory.read_recent(config["memory_dir"], "杭州西湖区")
            self.assertEqual(len(memories), 1)
            self.assertEqual(memories[0]["source"], "ai")
            self.assertEqual(memories[0]["complaint_count"], 1)

        self.assertEqual(insight.source, "ai")
        self.assertIn("异物投诉", insight.complaint_summary)
        self.assertEqual(insight.advice_by_store[1], ["封存相关批次", "回访投诉顾客并留存记录"])
        run.assert_called_once()

    def test_codex_failure_is_fail_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _config(Path(tmp))
            with (
                patch("app.agent.settings.get_agent_config", return_value=config),
                patch("app.agent._load_complaints", return_value={1: []}),
                patch("app.agent.run_codex_task", side_effect=agent.AgentError("接口不可用")),
            ):
                insight = agent.enrich(object(), [_risk()], date(2026, 12, 5), kind="realtime", region="杭州西湖区")

            memories = agent_memory.read_recent(config["memory_dir"], "杭州西湖区")

        self.assertEqual(insight.source, "fallback")
        self.assertIn("接口不可用", insight.error)
        self.assertEqual(insight.advice_by_store[1], ["立即停用相关批次"])
        self.assertEqual(memories[0]["source"], "fallback")
        self.assertIn("接口不可用", memories[0]["error"])

    def test_run_codex_task_builds_readonly_command_and_reads_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            schema = workspace / "contracts" / "push-insight.schema.json"
            schema.parent.mkdir(parents=True)
            schema.write_text("{}", encoding="utf-8")
            config = _config(root)
            commands: list[list[str]] = []

            def fake_run(command, timeout_seconds, cwd, stdin=None):
                commands.append(command)
                output_path = Path(command[command.index("-o") + 1])
                output_path.write_text(json.dumps({"ok": True}), encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch("app.agent._run_command", side_effect=fake_run):
                result = agent.run_codex_task(config, {"schema_version": "guming.agent-task/v1"})

            self.assertEqual(result, {"ok": True})
            command = commands[0]
            self.assertEqual(command[0], config["codex_bin"])
            self.assertIn("exec", command)
            self.assertIn("--output-schema", command)
            self.assertIn("-s", command)
            self.assertEqual(command[command.index("-s") + 1], "read-only")
            self.assertNotIn("-a", command)
            self.assertNotIn("-m", command)
            task_files = list((workspace / "runtime" / "tasks").glob("task-*.json"))
            self.assertEqual(len(task_files), 1)

    def test_test_connection_runs_version_and_minimal_json_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            (workspace / "contracts").mkdir(parents=True)
            (workspace / "contracts" / "ping.schema.json").write_text("{}", encoding="utf-8")
            config = _config(root)
            commands: list[list[str]] = []

            def fake_run(command, timeout_seconds, cwd, stdin=None):
                commands.append(command)
                if "--version" in command:
                    return subprocess.CompletedProcess(command, 0, "codex-cli 0.174.0\n", "")
                output_path = Path(command[command.index("-o") + 1])
                output_path.write_text('{"ok": true}', encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, '{"ok": true}', "")

            with (
                patch("app.agent.settings.get_agent_config", return_value=config),
                patch("app.agent._run_command", side_effect=fake_run),
            ):
                message = agent.test_connection(object())

        self.assertIn("AI 分析服务可用", message)
        self.assertIn("0.174.0", message)
        self.assertEqual(len(commands), 2)
        self.assertIn("exec", commands[1])
        self.assertIn("--output-schema", commands[1])
        self.assertNotIn("-m", commands[1])
        self.assertEqual(list((workspace / "runtime" / "tasks").glob("ping-*.json")), [])

    def test_parse_insight_rejects_store_outside_task(self) -> None:
        fallback = agent.PushInsight(
            region_summary="fallback",
            complaint_summary="fallback",
            complaint_count=0,
            advice_by_store={1: ["规则建议"]},
        )
        payload = {
            "region_summary": "区域总结",
            "complaint_summary": "投诉总结",
            "stores": [
                {"store_id": 1, "advice": ["建议一"]},
                {"store_id": 999, "advice": ["任务包外建议"]},
            ],
        }
        with self.assertRaisesRegex(agent.AgentError, "任务包之外"):
            agent.parse_insight(payload, fallback, [_risk()])

    def test_archive_prompt_uses_uploaded_markdown_template(self) -> None:
        task = {
            "kind": "chat_archive",
            "template": {
                "provided": True,
                "name": "归档示例.md",
                "markdown": "# 每日食安简报\n\n## 总体情况\n两句总结。",
                "truncated": False,
            },
        }

        prompt = agent._archive_summary_prompt(Path("/tmp/task.json"), task, "")

        self.assertIn("用户上传的归档 Markdown 示例", prompt)
        self.assertIn("## 总体情况", prompt)
        self.assertIn("document_markdown", prompt)
        self.assertIn("绝不能照抄", prompt)

    def test_json_code_fence_is_accepted(self) -> None:
        parsed = agent._extract_json('```json\n{"ok": true}\n```')
        self.assertEqual(parsed, {"ok": True})


if __name__ == "__main__":
    unittest.main()
