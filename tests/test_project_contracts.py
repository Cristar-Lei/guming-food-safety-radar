from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app import config


ROOT = Path(__file__).resolve().parent.parent


class ProjectContractTest(unittest.TestCase):
    def test_required_project_structure_exists(self) -> None:
        required = [
            "app/agent.py",
            "app/agent_memory.py",
            "app/insight_worker.py",
            "knowledge/registry.yaml",
            "knowledge/food-safety/risk-playbook.md",
            "knowledge/food-safety/risk-scorecard.md",
            "knowledge/food-safety/complaint-playbook.md",
            "knowledge/food-safety/push-style.md",
            "knowledge/food-safety/chat-archive-summary.md",
            "contracts/chat-archive-task.schema.json",
            "contracts/chat-archive-summary.schema.json",
            "memory/README.md",
            "scripts/tools/build_agent_context.py",
            "scripts/tools/validate_push_insight.py",
            "scripts/agent/analyze_region.py",
        ]
        for name in required:
            with self.subTest(path=name):
                self.assertTrue((ROOT / name).is_file(), name)

    def test_contracts_are_valid_json_and_require_core_fields(self) -> None:
        task = json.loads((ROOT / "contracts" / "agent-task.schema.json").read_text(encoding="utf-8"))
        result = json.loads((ROOT / "contracts" / "push-insight.schema.json").read_text(encoding="utf-8"))

        self.assertIn("stores", task["properties"])
        self.assertIn("memory", task["properties"])
        self.assertEqual(result["required"], ["region_summary", "complaint_summary", "stores"])
        self.assertEqual(result["properties"]["stores"]["items"]["properties"]["advice"]["maxItems"], 3)

        archive_task = json.loads(
            (ROOT / "contracts" / "chat-archive-task.schema.json").read_text(encoding="utf-8")
        )
        archive_result = json.loads(
            (ROOT / "contracts" / "chat-archive-summary.schema.json").read_text(encoding="utf-8")
        )
        self.assertEqual(archive_task["properties"]["kind"]["const"], "chat_archive")
        self.assertIn("messages", archive_task["required"])
        self.assertIn("overview", archive_result["required"])
        self.assertIn("key_points", archive_result["required"])
        self.assertEqual(archive_result["properties"]["suggestions"]["maxItems"], 5)

        registry = (ROOT / "knowledge" / "registry.yaml").read_text(encoding="utf-8")
        self.assertIn('task.kind == "chat_archive"', registry)
        self.assertIn("chat-archive-summary.md", registry)

    def test_local_demo_has_no_external_service_configuration(self) -> None:
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        banned = (
            "FEISHU_",
            "OPENAI_API_KEY",
            "CODEX_",
            "AGENT_ENABLED",
            "@openai/codex",
        )

        for name in banned:
            with self.subTest(name=name):
                self.assertNotIn(name, compose)
                self.assertNotIn(name, env_example)
                self.assertNotIn(name, dockerfile)
        self.assertFalse((ROOT / "manifest.yaml").exists())
        self.assertFalse((ROOT / "AGENTS.md").exists())
        self.assertFalse((ROOT / ".codex").exists())
        self.assertFalse((ROOT / ".agents").exists())
        self.assertFalse((ROOT / "agents").exists())
        self.assertFalse((ROOT / "tools").exists())
        self.assertFalse((ROOT / "docker-compose.codex-proxy.yml").exists())
        self.assertFalse((ROOT / "codex-home" / "config.toml.example").exists())

    def test_external_analysis_is_disabled_by_default(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.env_agent_enabled(), "0")


if __name__ == "__main__":
    unittest.main()
