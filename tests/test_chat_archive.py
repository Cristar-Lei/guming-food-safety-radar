from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from unittest.mock import Mock, call, patch

from app import chat_archive, feishu


class ChatArchiveTest(unittest.TestCase):
    def _raw_message(
        self,
        message_id: str,
        text: str,
        minute: int = 10,
        sender: str = "ou_manager",
    ) -> dict:
        return {
            "message_id": message_id,
            "msg_type": "text",
            "create_time": str(int(datetime(2026, 12, 6, 9, minute).timestamp() * 1000)),
            "sender": {"id": sender, "sender_type": "user"},
            "body": {"content": json.dumps({"text": text}, ensure_ascii=False)},
        }

    def test_message_text_supports_text_and_interactive_card_payloads(self) -> None:
        text_message = self._raw_message("om_1", "冰箱温度 9.8°C，需要核查")
        card_message = {
            "message_id": "om_2",
            "msg_type": "interactive",
            "body": {
                "content": json.dumps(
                    {
                        "title": "昨日城市食安日报",
                        "elements": [
                            {"tag": "div", "text": {"tag": "lark_md", "content": "需关注 2 家门店"}}
                        ],
                    },
                    ensure_ascii=False,
                )
            },
        }

        self.assertIn("9.8°C", chat_archive.message_text(text_message))
        card_text = chat_archive.message_text(card_message)
        self.assertIn("昨日城市食安日报", card_text)
        self.assertIn("需关注 2 家门店", card_text)

    def test_messages_are_deduplicated_sorted_and_classified(self) -> None:
        raw = [
            self._raw_message("om_late", "顾客投诉饮品发酸，已退款", 30),
            self._raw_message("om_early", "冰箱温度连续超过 8°C，触发风险告警", 5),
            self._raw_message("om_early", "重复消息", 5),
            {**self._raw_message("om_deleted", "已删除"), "deleted": True},
        ]

        messages = chat_archive.normalize_messages(raw, {"ou_manager": "杭州西湖区王敏"})

        self.assertEqual([message.message_id for message in messages], ["om_early", "om_late"])
        self.assertEqual(messages[0].sender_name, "杭州西湖区王敏")
        self.assertEqual(messages[0].category, "风险告警")
        self.assertEqual(messages[1].category, "投诉与售后")

    def test_classification_covers_daily_feedback_notice_and_other(self) -> None:
        self.assertEqual(chat_archive.classify_message("昨日城市食安日报：共 50 家门店"), "日报与总结")
        self.assertEqual(chat_archive.classify_message("门店已处理并完成整改"), "处理反馈")
        self.assertEqual(chat_archive.classify_message("今晚 8 点安排线上培训"), "运营通知")
        self.assertEqual(chat_archive.classify_message("收到，谢谢"), "其他")

    def test_document_blocks_use_ai_summary_instead_of_raw_messages(self) -> None:
        messages = chat_archive.normalize_messages(
            [
                self._raw_message("om_1", "原始逐条内容A：冰箱温度异常，请处理", 10),
                self._raw_message("om_2", "原始逐条内容B：顾客投诉饮品有异味", 20),
            ]
        )
        summary = chat_archive.ArchiveSummary(
            overview="本时段主要有 1 起冷链异常和 1 起饮品异味投诉。",
            risk_summary="1 家门店冷链温度异常，已通知店长复核。",
            complaint_summary="1 起饮品异味投诉，已进入售后处理。",
            handling_summary="本时段无处理闭环反馈。",
            daily_summary="本时段无日报消息。",
            operations_summary="本时段无运营通知。",
            key_points=["冷链异常仍需复核", "异味投诉已进入售后"],
            suggestions=["建议复核冷链温度记录", "建议跟进投诉处理结果"],
            source="ai",
        )

        blocks = chat_archive.build_document_blocks(
            messages,
            datetime(2026, 12, 6, 9, 0),
            datetime(2026, 12, 6, 10, 0),
            summary=summary,
        )
        content = json.dumps(blocks, ensure_ascii=False)

        self.assertIn("归档概览", content)
        self.assertIn("总体情况", content)
        self.assertIn("本时段主要有 1 起冷链异常", content)
        self.assertIn("1. 冷链异常仍需复核", content)
        self.assertIn("2. 建议跟进投诉处理结果", content)
        self.assertNotIn("原始逐条内容A", content)
        self.assertNotIn("原始逐条内容B", content)
        self.assertNotIn("AI 总结暂不可用", content)

    def test_fallback_document_blocks_are_still_available(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "冰箱温度异常，请处理", 10)]
        )

        blocks = chat_archive.build_document_blocks(
            messages,
            datetime(2026, 12, 6, 9, 0),
            datetime(2026, 12, 6, 10, 0),
        )
        content = json.dumps(blocks, ensure_ascii=False)

        self.assertIn("AI 总结暂不可用，以下为规则归纳", content)
        self.assertIn("风险告警 1 条", content)

    def test_summary_task_limits_and_marks_truncated_messages(self) -> None:
        messages = chat_archive.normalize_messages(
            [
                self._raw_message("om_1", "冰箱温度异常，请处理", 10),
                self._raw_message("om_2", "顾客投诉饮品有异味", 20),
                self._raw_message("om_3", "门店已完成整改", 30),
            ]
        )

        task = chat_archive.build_summary_task(
            messages,
            datetime(2026, 12, 6, 9, 0),
            datetime(2026, 12, 6, 10, 0),
            max_messages=2,
        )

        self.assertEqual(task["kind"], "chat_archive")
        self.assertEqual(task["total_messages"], 3)
        self.assertEqual(task["included_messages"], 2)
        self.assertTrue(task["truncated"])
        self.assertEqual(len(task["messages"]), 2)
        self.assertIn("knowledge/food-safety/chat-archive-summary.md", task["knowledge"]["files"])

    def test_summary_task_includes_uploaded_markdown_template(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "冰箱温度异常，请处理", 10)]
        )

        task = chat_archive.build_summary_task(
            messages,
            datetime(2026, 12, 6, 9, 0),
            datetime(2026, 12, 6, 10, 0),
            template_name="归档示例.md",
            template_markdown="# 每日食安简报\n\n## 总体情况\n写 2 句话。",
        )

        self.assertTrue(task["template"]["provided"])
        self.assertEqual(task["template"]["name"], "归档示例.md")
        self.assertIn("## 总体情况", task["template"]["markdown"])

    def test_save_template_validates_markdown_and_records_metadata(self) -> None:
        conn = Mock()
        with patch("app.chat_archive.settings.set_setting") as set_setting:
            chars = chat_archive.save_template(
                conn,
                "归档示例.md",
                "# 每日简报\n\n## 总体情况\n正文".encode("utf-8"),
                now=datetime(2026, 12, 6, 23, 40),
            )

        self.assertGreater(chars, 0)
        set_setting.assert_any_call(conn, "chat_archive_template_name", "归档示例.md")
        self.assertIn(
            call(conn, "chat_archive_template_markdown", "# 每日简报\n\n## 总体情况\n正文"),
            set_setting.call_args_list,
        )
        conn.commit.assert_called_once()

    def test_save_template_rejects_non_markdown_and_invalid_utf8(self) -> None:
        with self.assertRaises(chat_archive.ChatArchiveError):
            chat_archive.save_template(Mock(), "示例.txt", b"hello")
        with self.assertRaises(chat_archive.ChatArchiveError):
            chat_archive.save_template(Mock(), "示例.md", b"\xff\xfe")
        with self.assertRaises(chat_archive.ChatArchiveError):
            chat_archive.save_template(
                Mock(),
                "示例.md",
                ("# 标题\n" + "字" * chat_archive.ARCHIVE_TEMPLATE_MAX_CHARS).encode("utf-8"),
            )

    def test_summary_document_markdown_is_rendered_instead_of_fixed_sections(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "冰箱温度异常，请处理", 10)]
        )
        fallback = chat_archive.fallback_summary(messages)
        payload = {
            "overview": "本时段有 1 起冷链异常。",
            "risk_summary": "1 家门店温度异常。",
            "complaint_summary": "本时段无此类消息。",
            "handling_summary": "本时段无此类消息。",
            "daily_summary": "本时段无此类消息。",
            "operations_summary": "本时段无此类消息。",
            "key_points": ["冷链异常待复核"],
            "suggestions": ["建议复核温度记录"],
            "document_markdown": "# 每日食安简报\n\n## 一、总体情况\n本时段有 1 起冷链异常。\n\n- 温度异常门店：1 家",
        }
        summary = chat_archive.parse_summary(payload, fallback)

        blocks = chat_archive.build_document_blocks(
            messages,
            datetime(2026, 12, 6, 9, 0),
            datetime(2026, 12, 6, 10, 0),
            summary=summary,
        )
        content = json.dumps(blocks, ensure_ascii=False)

        self.assertIn("每日食安简报", content)
        self.assertIn("一、总体情况", content)
        self.assertIn("温度异常门店：1 家", content)
        self.assertNotIn("归档概览", content)

    def test_summarize_messages_uses_ai_result(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "冰箱温度异常，请处理", 10)]
        )
        payload = {
            "overview": "本时段有 1 起冷链异常。",
            "risk_summary": "1 家门店温度异常。",
            "complaint_summary": "本时段无此类消息。",
            "handling_summary": "本时段无此类消息。",
            "daily_summary": "本时段无此类消息。",
            "operations_summary": "本时段无此类消息。",
            "key_points": ["冷链异常待复核"],
            "suggestions": ["建议复核温度记录"],
        }
        config = {"enabled": True, "configured": True}

        with (
            patch("app.chat_archive.settings.get_agent_config", return_value=config),
            patch("app.chat_archive.agent.run_archive_summary_task", return_value=payload) as run_task,
        ):
            summary = chat_archive.summarize_messages(
                Mock(),
                messages,
                datetime(2026, 12, 6, 9, 0),
                datetime(2026, 12, 6, 10, 0),
            )

        self.assertEqual(summary.source, "ai")
        self.assertEqual(summary.overview, "本时段有 1 起冷链异常。")
        self.assertEqual(run_task.call_args.args[1]["kind"], "chat_archive")

    def test_summarize_messages_falls_back_when_ai_fails(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "冰箱温度异常，请处理", 10)]
        )

        with (
            patch(
                "app.chat_archive.settings.get_agent_config",
                return_value={"enabled": True, "configured": True},
            ),
            patch(
                "app.chat_archive.agent.run_archive_summary_task",
                side_effect=RuntimeError("analysis unavailable"),
            ),
        ):
            summary = chat_archive.summarize_messages(
                Mock(),
                messages,
                datetime(2026, 12, 6, 9, 0),
                datetime(2026, 12, 6, 10, 0),
            )

        self.assertEqual(summary.source, "fallback")
        self.assertIn("analysis unavailable", summary.error)
        self.assertIn("风险告警", summary.overview)

    def test_summarize_messages_skips_ai_when_window_is_empty(self) -> None:
        with (
            patch("app.chat_archive.settings.get_agent_config") as get_config,
            patch("app.chat_archive.agent.run_archive_summary_task") as run_task,
        ):
            summary = chat_archive.summarize_messages(
                Mock(),
                [],
                datetime(2026, 12, 6, 9, 0),
                datetime(2026, 12, 6, 10, 0),
            )

        self.assertEqual(summary.overview, "本时段没有可读取的群消息。")
        self.assertEqual(summary.key_points, ["本时段无群消息。"])
        content = json.dumps(
            chat_archive.build_document_blocks(
                [],
                datetime(2026, 12, 6, 9, 0),
                datetime(2026, 12, 6, 10, 0),
                summary=summary,
            ),
            ensure_ascii=False,
        )
        self.assertIn("本时段没有可读取的群消息", content)
        self.assertNotIn("AI 总结暂不可用", content)
        get_config.assert_not_called()
        run_task.assert_not_called()

    def test_bitable_records_include_category_sender_content_and_doc_link(self) -> None:
        messages = chat_archive.normalize_messages(
            [self._raw_message("om_1", "顾客投诉饮品发酸")]
        )

        records = chat_archive.build_bitable_records(
            messages,
            date(2026, 12, 6),
            "https://feishu.cn/docx/doxcn_1",
        )

        fields = records[0]["fields"]
        self.assertEqual(fields["归档日期"], "2026-12-06")
        self.assertEqual(fields["分类"], "投诉与售后")
        self.assertIn("顾客投诉饮品发酸", fields["原始内容"])
        self.assertEqual(fields["归档文档"], "https://feishu.cn/docx/doxcn_1")

    def test_bitable_url_keeps_single_table_parameter(self) -> None:
        url = "https://feishu.cn/base/bascn_1?table=tbl_old&view=all"

        updated = chat_archive._with_table_param(url, "tbl_new")

        self.assertEqual(updated.count("table="), 1)
        self.assertIn("table=tbl_new", updated)
        self.assertIn("view=all", updated)
        self.assertEqual(
            chat_archive._with_table_param(updated, "tbl_new"),
            updated,
        )

    @patch("app.chat_archive.db.fetch_one")
    def test_archive_window_starts_from_last_successful_run(self, fetch_one) -> None:
        fetch_one.return_value = {"window_end": datetime(2026, 12, 5, 23, 30)}

        start = chat_archive.archive_window_start(object(), datetime(2026, 12, 6, 23, 30))

        self.assertEqual(start, datetime(2026, 12, 5, 23, 30))

    def test_scheduled_run_retries_failed_attempt_without_document(self) -> None:
        conn = Mock()
        existing = {
            "id": 12,
            "status": "failed",
            "attempts": 1,
            "window_start": datetime(2026, 12, 6, 0, 0),
            "doc_token": "",
            "finished_at": datetime(2026, 12, 6, 22, 55),
        }
        with (
            patch("app.chat_archive.db.execute", side_effect=[(0, 0), (0, 1)]) as execute,
            patch("app.chat_archive.db.fetch_one", return_value=existing),
        ):
            run_id, created = chat_archive.create_run(
                conn,
                datetime(2026, 12, 6, 23, 10),
                "scheduled",
            )

        self.assertEqual((run_id, created), (12, True))
        self.assertIn("chat_archive_runs SET status = 'running'", execute.call_args_list[1].args[1])
        self.assertIn("attempts + 1", execute.call_args_list[1].args[1])

    def test_scheduled_run_does_not_retry_when_document_already_created(self) -> None:
        conn = Mock()
        existing = {
            "id": 13,
            "status": "failed",
            "attempts": 1,
            "window_start": datetime(2026, 12, 6, 0, 0),
            "doc_token": "doxcn_existing",
            "finished_at": datetime(2026, 12, 6, 22, 0),
        }
        with (
            patch("app.chat_archive.db.execute", return_value=(0, 0)) as execute,
            patch("app.chat_archive.db.fetch_one", return_value=existing),
        ):
            run_id, created = chat_archive.create_run(
                conn,
                datetime(2026, 12, 6, 23, 10),
                "scheduled",
            )

        self.assertEqual((run_id, created), (13, False))
        self.assertEqual(execute.call_count, 1)

    def test_scheduled_run_respects_retry_limit(self) -> None:
        conn = Mock()
        existing = {
            "id": 14,
            "status": "failed",
            "attempts": chat_archive.ARCHIVE_MAX_ATTEMPTS,
            "window_start": datetime(2026, 12, 6, 0, 0),
            "doc_token": "",
            "finished_at": datetime(2026, 12, 6, 22, 0),
        }
        with (
            patch("app.chat_archive.db.execute", return_value=(0, 0)),
            patch("app.chat_archive.db.fetch_one", return_value=existing),
        ):
            run_id, created = chat_archive.create_run(
                conn,
                datetime(2026, 12, 6, 23, 10),
                "scheduled",
            )

        self.assertEqual((run_id, created), (14, False))

    def test_archive_document_title_uses_unpadded_date(self) -> None:
        self.assertEqual(
            chat_archive.archive_document_title(date(2026, 12, 6)),
            "2026-12-6 奶茶雷达归档",
        )

    def test_folder_token_accepts_raw_token_and_folder_url(self) -> None:
        self.assertEqual(chat_archive.normalize_folder_token("fldcn_token"), "fldcn_token")
        self.assertEqual(
            chat_archive.normalize_folder_token(
                "https://pcnaone.feishu.cn/drive/folder/fldcn_folder?from=space"
            ),
            "fldcn_folder",
        )
        self.assertEqual(
            chat_archive.normalize_folder_token("https://pcnaone.feishu.cn/docx/doxcn_document"),
            "",
        )

    def test_transfer_archive_ownership_uses_first_admin_and_grants_all_managers(self) -> None:
        with (
            patch(
                "app.chat_archive.feishu.get_chat_info",
                return_value={
                    "owner_id_type": "open_id",
                    "owner_id": "ou_owner",
                    "user_manager_id_list": ["ou_admin1", "ou_admin2"],
                },
            ),
            patch("app.chat_archive.feishu.chat_manager_open_ids", wraps=feishu.chat_manager_open_ids),
            patch("app.chat_archive.feishu.grant_cloud_document_permission") as grant,
            patch("app.chat_archive.feishu.transfer_cloud_document_owner") as transfer,
        ):
            result = chat_archive._transfer_archive_ownership(
                "cli_test",
                "secret",
                "oc_group",
                "doxcn_1",
                "bascn_1",
                "fldcn_1",
            )

        self.assertEqual(result["owner_open_id"], "ou_admin1")
        self.assertEqual(result["manager_open_ids"], ["ou_admin1", "ou_admin2", "ou_owner"])
        self.assertEqual(result["error"], "")
        self.assertEqual(
            [call.args[4] for call in grant.call_args_list],
            ["ou_admin1", "ou_admin2", "ou_owner", "ou_admin1", "ou_admin2", "ou_owner"],
        )
        self.assertEqual(
            [(call.args[3], call.args[4]) for call in transfer.call_args_list],
            [("docx", "ou_admin1"), ("bitable", "ou_admin1")],
        )
        self.assertTrue(all(call.kwargs["stay_put"] is True for call in transfer.call_args_list))

    def test_transfer_archive_ownership_reports_missing_manager(self) -> None:
        with (
            patch("app.chat_archive.feishu.get_chat_info", return_value={"owner_id_type": "user_id"}),
            patch("app.chat_archive.feishu.transfer_cloud_document_owner") as transfer,
        ):
            result = chat_archive._transfer_archive_ownership(
                "cli_test",
                "secret",
                "oc_group",
                "doxcn_1",
                "bascn_1",
                "",
            )

        self.assertEqual(result["owner_open_id"], "")
        self.assertIn("未找到可用的用户管理员或群主", result["error"])
        transfer.assert_not_called()

    def test_execute_run_creates_document_and_writes_bitable_records(self) -> None:
        run = {
            "id": 7,
            "run_date": date(2026, 12, 6),
            "window_start": datetime(2026, 12, 6, 9, 0),
            "window_end": datetime(2026, 12, 6, 10, 0),
        }
        raw = [self._raw_message("om_1", "原始逐条内容：冰箱温度异常，请立即处理", 15)]
        summary = chat_archive.ArchiveSummary(
            overview="AI 归纳：1 家门店冷链温度异常。",
            risk_summary="1 家门店需要复核冷链温度。",
            complaint_summary="本时段无此类消息。",
            handling_summary="本时段无此类消息。",
            daily_summary="本时段无此类消息。",
            operations_summary="本时段无此类消息。",
            key_points=["冷链异常待复核"],
            suggestions=["建议复核冷链温度记录"],
            source="ai",
        )
        calls: list[str] = []
        conn = Mock()
        values = {
            "chat_archive_folder_token": "https://pcnaone.feishu.cn/drive/folder/fldcn_folder?from=space",
            "chat_archive_bitable_app_token": "",
            "chat_archive_bitable_table_id": "",
            "chat_archive_bitable_url": "",
            "chat_archive_bitable_name": "奶茶门店聊天归档",
            "feishu_at_open_id": "",
        }
        with (
            patch("app.chat_archive.db.connect", return_value=conn),
            patch("app.chat_archive.db.fetch_one", return_value=run),
            patch("app.chat_archive.db.execute", return_value=(0, 1)),
            patch("app.chat_archive._sender_names", return_value={"ou_manager": "王敏"}),
            patch("app.chat_archive._update_run") as update_run,
            patch("app.chat_archive.settings.get_feishu_app_credentials", return_value=("cli_test", "secret")),
            patch("app.chat_archive.settings.get_feishu_status", return_value={"chat_id": "oc_group"}),
            patch(
                "app.chat_archive.settings.get_setting",
                side_effect=lambda _conn, key, default="": values.get(key, default),
            ),
            patch("app.chat_archive.settings.set_setting") as set_setting,
            patch("app.chat_archive.feishu.list_chat_messages", return_value=raw),
            patch(
                "app.chat_archive.summarize_messages",
                side_effect=lambda *_args, **_kwargs: calls.append("summary") or summary,
            ) as summarize,
            patch(
                "app.chat_archive.feishu.create_docx_document",
                side_effect=lambda *_args, **_kwargs: calls.append("document")
                or {"document_id": "doxcn_1", "url": "https://feishu.cn/docx/doxcn_1"},
            ) as create_doc,
            patch("app.chat_archive.feishu.append_docx_blocks", return_value=3) as append_blocks,
            patch(
                "app.chat_archive._ensure_bitable",
                return_value=("bascn_1", "tbl_1", "https://feishu.cn/base/bascn_1?table=tbl_1"),
            ),
            patch(
                "app.chat_archive.feishu.batch_create_bitable_records",
                side_effect=lambda *_args, **_kwargs: calls.append("records") or 1,
            ) as create_records,
            patch(
                "app.chat_archive.feishu.get_chat_info",
                return_value={
                    "owner_id_type": "open_id",
                    "owner_id": "ou_owner",
                    "user_manager_id_list": ["ou_admin1", "ou_admin2"],
                },
            ),
            patch("app.chat_archive.feishu.grant_cloud_document_permission") as grant,
            patch(
                "app.chat_archive.feishu.transfer_cloud_document_owner",
                side_effect=lambda *_args, **_kwargs: calls.append("ownership"),
            ) as transfer,
        ):
            result = chat_archive.execute_run(7)

        self.assertEqual(result["message_count"], 1)
        self.assertEqual(result["category_counts"]["风险告警"], 1)
        self.assertEqual(result["summary_source"], "ai")
        self.assertEqual(result["doc_url"], "https://feishu.cn/docx/doxcn_1")
        self.assertEqual(result["owner_open_id"], "ou_admin1")
        self.assertEqual(result["manager_open_ids"], ["ou_admin1", "ou_admin2", "ou_owner"])
        self.assertEqual(calls, ["summary", "document", "records", "ownership", "ownership"])
        summarize.assert_called_once()
        self.assertEqual(create_doc.call_args.args[2], "2026-12-6 奶茶雷达归档")
        self.assertEqual(create_doc.call_args.args[3], "fldcn_folder")
        append_blocks.assert_called_once()
        appended = json.dumps(append_blocks.call_args.args[3], ensure_ascii=False)
        self.assertIn("AI 归纳：1 家门店冷链温度异常", appended)
        self.assertNotIn("原始逐条内容", appended)
        create_records.assert_called_once()
        record = create_records.call_args.args[4][0]["fields"]
        self.assertIn("原始逐条内容", record["原始内容"])
        self.assertEqual(grant.call_count, 6)
        self.assertEqual(transfer.call_count, 2)
        update_run.assert_called_once()
        self.assertIsNone(update_run.call_args.kwargs["error"])
        self.assertTrue(any(call.args[1] == "chat_archive_last_success_at" for call in set_setting.call_args_list))
        conn.close.assert_called_once()

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_history_permission_error_mentions_message_scope(self, get_json, _token) -> None:
        get_json.return_value = {"code": 99991672, "msg": "missing im:message:readonly"}

        with self.assertRaises(feishu.FeishuError) as raised:
            feishu.list_chat_messages("cli_test", "secret", "oc_group", 100, 200)

        self.assertIn("im:message:readonly", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
