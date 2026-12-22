from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import feishu, settings


class FeishuSettingsTest(unittest.TestCase):
    @patch("app.settings.get_setting")
    def test_auto_prefers_complete_app_bot(self, get_setting) -> None:
        values = {
            "feishu_send_mode": "auto",
            "feishu_app_id": "cli_test",
            "feishu_app_secret": "secret",
            "feishu_chat_id": "oc_group",
            "feishu_webhook_url": "https://example.test/hook",
        }
        with patch.dict(
            os.environ,
            {
                "FEISHU_SEND_MODE": "",
                "FEISHU_APP_ID": "",
                "FEISHU_APP_SECRET": "",
                "FEISHU_CHAT_ID": "",
                "FEISHU_WEBHOOK_URL": "",
            },
            clear=False,
        ):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            status = settings.get_feishu_status(object())
            target = settings.get_feishu_target(object())

        self.assertTrue(status["configured"])
        self.assertEqual(status["label"], "飞书应用机器人")
        self.assertEqual(status["target_mode"], "app")
        self.assertEqual(target.mode, "app")
        self.assertNotIn("app_secret", status)
        self.assertNotIn("secret", status.values())

    @patch("app.settings.get_setting")
    def test_auto_falls_back_to_webhook_when_app_is_partial(self, get_setting) -> None:
        values = {
            "feishu_send_mode": "auto",
            "feishu_app_id": "cli_test",
            "feishu_webhook_url": "https://example.test/hook",
        }
        with patch.dict(os.environ, {"FEISHU_SEND_MODE": "", "FEISHU_APP_ID": "", "FEISHU_APP_SECRET": "", "FEISHU_CHAT_ID": "", "FEISHU_WEBHOOK_URL": ""}, clear=False):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            status = settings.get_feishu_status(object())
            target = settings.get_feishu_target(object())

        self.assertEqual(status["target_mode"], "webhook")
        self.assertEqual(target.mode, "webhook")

    @patch("app.settings.get_setting")
    def test_explicit_app_mode_reports_missing_fields(self, get_setting) -> None:
        values = {
            "feishu_send_mode": "app",
            "feishu_app_id": "cli_test",
            "feishu_app_secret": "secret",
        }
        with patch.dict(os.environ, {"FEISHU_SEND_MODE": "", "FEISHU_APP_ID": "", "FEISHU_APP_SECRET": "", "FEISHU_CHAT_ID": "", "FEISHU_WEBHOOK_URL": ""}, clear=False):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            status = settings.get_feishu_status(object())
            with self.assertRaises(feishu.FeishuError):
                settings.get_feishu_target(object())

        self.assertEqual(status["target_mode"], "")
        self.assertIn("chat_id", status["error"])

    @patch("app.settings.get_setting")
    def test_explicit_webhook_mode_without_webhook_is_error(self, get_setting) -> None:
        values = {"feishu_send_mode": "webhook"}
        with patch.dict(os.environ, {"FEISHU_SEND_MODE": "", "FEISHU_APP_ID": "", "FEISHU_APP_SECRET": "", "FEISHU_CHAT_ID": "", "FEISHU_WEBHOOK_URL": ""}, clear=False):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            status = settings.get_feishu_status(object())

        self.assertEqual(status["target_mode"], "")
        self.assertIn("Webhook", status["error"])

    @patch("app.settings.get_setting")
    def test_environment_configuration_can_drive_app_bot(self, get_setting) -> None:
        values: dict[str, str] = {}
        with patch.dict(
            os.environ,
            {
                "FEISHU_SEND_MODE": "app",
                "FEISHU_APP_ID": "cli_env",
                "FEISHU_APP_SECRET": "env-secret",
                "FEISHU_CHAT_ID": "oc_env",
                "FEISHU_WEBHOOK_URL": "",
            },
            clear=False,
        ):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            status = settings.get_feishu_status(object())
            target = settings.get_feishu_target(object())

        self.assertEqual(status["source"], "environment")
        self.assertEqual(target.app_id, "cli_env")
        self.assertEqual(target.chat_id, "oc_env")

    @patch("app.settings.get_setting")
    def test_app_credentials_can_be_resolved_before_chat_id_exists(self, get_setting) -> None:
        values = {
            "feishu_app_id": "cli_test",
            "feishu_app_secret": "secret",
        }
        with patch.dict(
            os.environ,
            {
                "FEISHU_SEND_MODE": "",
                "FEISHU_APP_ID": "",
                "FEISHU_APP_SECRET": "",
                "FEISHU_CHAT_ID": "",
                "FEISHU_WEBHOOK_URL": "",
            },
            clear=False,
        ):
            get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
            app_id, app_secret = settings.get_feishu_app_credentials(object())

        self.assertEqual(app_id, "cli_test")
        self.assertEqual(app_secret, "secret")


    @patch("app.settings.shutil.which", return_value="/usr/local/bin/codex")
    @patch("app.settings.get_setting")
    def test_agent_config_inherits_codex_home_toml(self, get_setting, which) -> None:
        root = Path(__file__).resolve().parent.parent
        values = {
            "agent_enabled": "1",
            "agent_model": "database-model-must-be-ignored",
            "agent_timeout_seconds": "240",
        }
        with tempfile.TemporaryDirectory() as tmp:
            codex_home = Path(tmp) / ".codex"
            codex_home.mkdir()
            (codex_home / "config.toml").write_text(
                'model = "deepseek-flash"\n'
                'model_provider = "local_proxy"\n'
                'model_reasoning_effort = "high"\n'
                '\n'
                '[model_providers.local_proxy]\n'
                'name = "proxy"\n'
                'base_url = "http://provider-proxy:8090"\n'
                'wire_api = "responses"\n',
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "AGENT_ENABLED": "1",
                    "CODEX_TIMEOUT_SECONDS": "",
                    "CODEX_BIN": "codex",
                    "CODEX_WORKSPACE": str(root),
                    "AGENT_MEMORY_DIR": str(root / "runtime" / "memory"),
                    "CODEX_SANDBOX": "read-only",
                    "CODEX_HOME": str(codex_home),
                },
                clear=False,
            ):
                get_setting.side_effect = lambda _conn, key, default="": values.get(key, default)
                config = settings.get_agent_config(object())
                status = settings.get_agent_status(object())

        self.assertTrue(config["enabled"])
        self.assertTrue(config["configured"])
        self.assertEqual(config["model"], "deepseek-flash")
        self.assertEqual(config["model_provider"], "local_proxy")
        self.assertEqual(config["model_reasoning_effort"], "high")
        self.assertEqual(config["model_source"], "模型配置文件")
        self.assertEqual(config["codex_config_path"], str(codex_home / "config.toml"))
        self.assertTrue(config["codex_config_digest"])
        self.assertEqual(config["timeout_seconds"], 240)
        self.assertEqual(config["codex_bin"], "/usr/local/bin/codex")
        self.assertEqual(config["sandbox"], "read-only")
        self.assertEqual(status["model"], "deepseek-flash")
        self.assertFalse(status["error"])
        self.assertNotEqual(config["model"], values["agent_model"])
        which.assert_called()

    @patch("app.settings.shutil.which", return_value="/usr/local/bin/codex")
    @patch("app.settings.get_setting")
    def test_agent_config_without_codex_toml_uses_codex_defaults(self, get_setting, which) -> None:
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                {
                    "AGENT_ENABLED": "1",
                    "CODEX_TIMEOUT_SECONDS": "",
                    "CODEX_BIN": "codex",
                    "CODEX_WORKSPACE": str(root),
                    "AGENT_MEMORY_DIR": str(root / "runtime" / "memory"),
                    "CODEX_SANDBOX": "read-only",
                    "CODEX_HOME": tmp,
                },
                clear=False,
            ):
                get_setting.side_effect = lambda _conn, key, default="": default
                config = settings.get_agent_config(object())

        self.assertTrue(config["configured"])
        self.assertEqual(config["model"], "")
        self.assertEqual(config["model_source"], "系统默认配置")
        self.assertFalse(config["codex_config_exists"])
        which.assert_called()

    @patch("app.settings.shutil.which", return_value="/usr/local/bin/codex")
    @patch("app.settings.get_setting")
    def test_invalid_codex_toml_blocks_agent_configuration(self, get_setting, which) -> None:
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            codex_home = Path(tmp) / ".codex"
            codex_home.mkdir()
            (codex_home / "config.toml").write_text('model = [broken\n', encoding="utf-8")
            with patch.dict(
                os.environ,
                {
                    "AGENT_ENABLED": "1",
                    "CODEX_TIMEOUT_SECONDS": "",
                    "CODEX_BIN": "codex",
                    "CODEX_WORKSPACE": str(root),
                    "AGENT_MEMORY_DIR": str(root / "runtime" / "memory"),
                    "CODEX_SANDBOX": "read-only",
                    "CODEX_HOME": str(codex_home),
                },
                clear=False,
            ):
                get_setting.side_effect = lambda _conn, key, default="": default
                config = settings.get_agent_config(object())
                status = settings.get_agent_status(object())

        self.assertFalse(config["configured"])
        self.assertIn("模型配置无法读取", status["error"])
        which.assert_called()

    def test_realtime_interval_supports_minutes_and_hours(self) -> None:
        self.assertEqual(settings.interval_to_seconds(15, "minutes"), 15 * 60)
        self.assertEqual(settings.interval_to_seconds(2, "hours"), 2 * 60 * 60)
        self.assertEqual(settings.interval_to_seconds(0, "minutes"), 60)
        self.assertEqual(settings.interval_to_seconds(48, "hours"), 24 * 60 * 60)
        self.assertEqual(settings.interval_editor_value(90 * 60), (90, "minutes"))
        self.assertEqual(settings.interval_editor_value(2 * 60 * 60), (2, "hours"))
        self.assertEqual(settings.format_interval(15 * 60), "15 分钟")
        self.assertEqual(settings.format_interval(2 * 60 * 60), "2 小时")

    def test_realtime_quiet_defaults_are_disabled_with_cross_midnight_window(self) -> None:
        self.assertEqual(settings.DEFAULTS["realtime_quiet_enabled"], "0")
        self.assertEqual(settings.DEFAULTS["realtime_quiet_interval_seconds"], "60")
        self.assertEqual(settings.DEFAULTS["realtime_quiet_start"], "22:00")
        self.assertEqual(settings.DEFAULTS["realtime_quiet_end"], "08:00")


if __name__ == "__main__":
    unittest.main()
