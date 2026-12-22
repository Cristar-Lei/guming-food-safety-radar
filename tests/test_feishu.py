from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from app import feishu


class FeishuPushTest(unittest.TestCase):
    def setUp(self) -> None:
        feishu.clear_token_cache()

    @patch("app.feishu.urlopen")
    def test_get_http_error_includes_endpoint_code_and_message(self, urlopen_mock) -> None:
        urlopen_mock.side_effect = HTTPError(
            "https://open.feishu.cn/open-apis/im/v1/messages?container_id=oc_group",
            403,
            "Forbidden",
            {},
            io.BytesIO(
                b'{"code":99991672,"msg":"Access denied. missing im:message:readonly"}'
            ),
        )

        with self.assertRaises(feishu.FeishuError) as raised:
            feishu._get_json("https://open.feishu.cn/open-apis/im/v1/messages?container_id=oc_group")

        message = str(raised.exception)
        self.assertIn("HTTP 403", message)
        self.assertIn("GET /open-apis/im/v1/messages", message)
        self.assertIn("code=99991672", message)
        self.assertIn("im:message:readonly", message)

    @patch("app.feishu.urlopen")
    def test_post_http_error_includes_endpoint_and_plain_body(self, urlopen_mock) -> None:
        urlopen_mock.side_effect = HTTPError(
            "https://open.feishu.cn/open-apis/docx/v1/documents",
            403,
            "Forbidden",
            {},
            io.BytesIO(b"Forbidden by folder policy"),
        )

        with self.assertRaises(feishu.FeishuError) as raised:
            feishu._post_json(
                "https://open.feishu.cn/open-apis/docx/v1/documents",
                {"title": "归档"},
            )

        message = str(raised.exception)
        self.assertIn("POST /open-apis/docx/v1/documents", message)
        self.assertIn("Forbidden by folder policy", message)

    @patch("app.feishu._post_json")
    def test_webhook_card_failure_falls_back_to_text(self, post_json) -> None:
        post_json.side_effect = [feishu.FeishuError("card rejected"), {"code": 0, "msg": "success"}]
        result = feishu.send_card("https://example.test/hook", {"header": {}}, "纯文本兜底")
        self.assertEqual(result["mode"], "text")
        self.assertEqual(result["channel"], "webhook")
        self.assertIn("回退文本", result["message"])
        self.assertEqual(post_json.call_count, 2)

    @patch("app.feishu._post_json")
    def test_webhook_card_success_does_not_send_text(self, post_json) -> None:
        post_json.return_value = {"code": 0, "msg": "success"}
        result = feishu.send_card("https://example.test/hook", {"header": {}}, "纯文本兜底")
        self.assertEqual(result["mode"], "interactive")
        self.assertEqual(result["channel"], "webhook")
        self.assertEqual(post_json.call_count, 1)

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_app_card_uses_message_api_and_json_content(self, post_json, _token) -> None:
        post_json.return_value = {"code": 0, "msg": "success", "data": {"message_id": "om_1"}}
        result = feishu.send_app_card("cli_test", "secret", "oc_group", {"header": {"template": "red"}}, "纯文本兜底")

        self.assertEqual(result["mode"], "interactive")
        self.assertEqual(result["channel"], "app")
        self.assertEqual(post_json.call_count, 1)
        url, payload = post_json.call_args.args[:2]
        self.assertIn("/open-apis/im/v1/messages?receive_id_type=chat_id", url)
        self.assertEqual(payload["receive_id"], "oc_group")
        self.assertEqual(payload["msg_type"], "interactive")
        self.assertEqual(json.loads(payload["content"]), {"header": {"template": "red"}})
        self.assertEqual(post_json.call_args.kwargs["headers"]["Authorization"], "Bearer tenant-token")

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_app_card_failure_falls_back_to_text(self, post_json, _token) -> None:
        post_json.side_effect = [feishu.FeishuError("card rejected"), {"code": 0, "msg": "success"}]
        result = feishu.send_app_card("cli_test", "secret", "oc_group", {"header": {}}, "纯文本兜底")

        self.assertEqual(result["mode"], "text")
        self.assertEqual(result["channel"], "app")
        self.assertEqual(post_json.call_count, 2)
        second_payload = post_json.call_args_list[1].args[1]
        self.assertEqual(second_payload["msg_type"], "text")
        self.assertIn("纯文本兜底", json.loads(second_payload["content"])["text"])

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_app_test_message_uses_chat_id(self, post_json, _token) -> None:
        post_json.return_value = {"code": 0, "msg": "success"}
        result = feishu.send_app_test_message("cli_test", "secret", "oc_group")
        self.assertEqual(result["code"], 0)
        payload = post_json.call_args.args[1]
        self.assertEqual(payload["receive_id"], "oc_group")
        self.assertEqual(payload["msg_type"], "text")
        self.assertIn("测试成功", json.loads(payload["content"])["text"])

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_app_target_can_send_private_message_by_open_id(self, post_json, _token) -> None:
        post_json.return_value = {"code": 0, "msg": "success"}
        target = feishu.FeishuTarget(
            mode="app",
            app_id="cli_test",
            app_secret="secret",
            open_id="ou_user",
        )
        result = feishu.send_card_to_target(target, {"header": {}}, "纯文本兜底")
        self.assertEqual(result["channel"], "app")
        url, payload = post_json.call_args.args[:2]
        self.assertIn("receive_id_type=open_id", url)
        self.assertEqual(payload["receive_id"], "ou_user")

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_list_chats_returns_bot_groups(self, get_json, _token) -> None:
        get_json.return_value = {
            "code": 0,
            "data": {"items": [{"chat_id": "oc_1", "name": "食安运营群"}]},
        }
        chats = feishu.list_chats("cli_test", "secret")
        self.assertEqual([chat["chat_id"] for chat in chats], ["oc_1"])
        self.assertIn("/open-apis/im/v1/chats?page_size=50", get_json.call_args.args[0])

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_get_chat_info_uses_open_id_and_returns_managers(self, get_json, _token) -> None:
        get_json.return_value = {
            "code": 0,
            "data": {
                "owner_id_type": "open_id",
                "owner_id": "ou_owner",
                "user_manager_id_list": ["ou_admin"],
            },
        }

        chat = feishu.get_chat_info("cli_test", "secret", "oc_group")

        self.assertEqual(chat["user_manager_id_list"], ["ou_admin"])
        url = get_json.call_args.args[0]
        self.assertIn("/open-apis/im/v1/chats/oc_group", url)
        self.assertIn("user_id_type=open_id", url)

    def test_chat_manager_open_ids_lists_admins_then_owner(self) -> None:
        result = feishu.chat_manager_open_ids(
            {
                "owner_id_type": "open_id",
                "owner_id": "ou_owner",
                "user_manager_id_list": ["ou_admin", "ou_owner"],
            }
        )
        self.assertEqual(result, ["ou_admin", "ou_owner"])

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_transfer_cloud_document_owner_posts_target_and_keeps_old_access(self, post_json, _token) -> None:
        post_json.return_value = {"code": 0, "msg": "success", "data": {}}

        feishu.transfer_cloud_document_owner(
            "cli_test",
            "secret",
            "doxcn_1",
            "docx",
            "ou_admin",
            stay_put=True,
        )

        url, payload = post_json.call_args.args[:2]
        self.assertIn("/open-apis/drive/v1/permissions/doxcn_1/members/transfer_owner", url)
        self.assertIn("type=docx", url)
        self.assertIn("remove_old_owner=false", url)
        self.assertIn("stay_put=true", url)
        self.assertIn("old_owner_perm=full_access", url)
        self.assertEqual(payload, {"member_type": "openid", "member_id": "ou_admin"})
        self.assertEqual(post_json.call_args.kwargs["headers"]["Authorization"], "Bearer tenant-token")

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_list_chat_members_returns_open_ids(self, get_json, _token) -> None:
        get_json.return_value = {
            "code": 0,
            "data": {
                "items": [{"member_id": "ou_gongshu", "name": "杭州拱墅区"}],
                "has_more": False,
                "page_token": "",
            },
        }
        members = feishu.list_chat_members("cli_test", "secret", "oc_group")
        self.assertEqual(members[0]["member_id"], "ou_gongshu")
        self.assertEqual(members[0]["open_id"], "ou_gongshu")
        self.assertEqual(members[0]["id_type"], "open_id")
        url = get_json.call_args.args[0]
        self.assertIn("/open-apis/im/v1/chats/oc_group/members", url)
        self.assertIn("member_id_type=open_id", url)

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_list_chat_members_surfaces_permission_error(self, get_json, _token) -> None:
        get_json.return_value = {"code": 99991672, "msg": "missing im:chat.members:read"}

        with self.assertRaises(feishu.FeishuError) as raised:
            feishu.list_chat_members("cli_test", "secret", "oc_group")

        self.assertIn("im:chat.members:read", str(raised.exception))
        self.assertIn("missing im:chat.members:read", str(raised.exception))
        self.assertEqual(get_json.call_count, 1)

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_list_chat_members_uses_member_id_type_from_response(self, get_json, _token) -> None:
        get_json.return_value = {
            "code": 0,
            "data": {
                "items": [
                    {
                        "member_id_type": "open_id",
                        "member_id": "ou_liuning",
                        "name": "西安雁塔区刘宁",
                    }
                ],
                "has_more": False,
                "page_token": "",
            },
        }

        members = feishu.list_chat_members("cli_test", "secret", "oc_group")

        self.assertEqual(members[0]["id_type"], "open_id")
        self.assertEqual(members[0]["open_id"], "ou_liuning")

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._get_json")
    def test_list_chat_messages_paginates_history_window(self, get_json, _token) -> None:
        get_json.side_effect = [
            {
                "code": 0,
                "data": {
                    "items": [{"message_id": "om_1", "msg_type": "text"}],
                    "has_more": True,
                    "page_token": "next-page",
                },
            },
            {
                "code": 0,
                "data": {
                    "items": [{"message_id": "om_2", "msg_type": "text"}],
                    "has_more": False,
                    "page_token": "",
                },
            },
        ]

        messages = feishu.list_chat_messages("cli_test", "secret", "oc_group", 100, 200)

        self.assertEqual([message["message_id"] for message in messages], ["om_1", "om_2"])
        first_url = get_json.call_args_list[0].args[0]
        second_url = get_json.call_args_list[1].args[0]
        self.assertIn("container_id_type=chat", first_url)
        self.assertIn("container_id=oc_group", first_url)
        self.assertIn("start_time=100", first_url)
        self.assertIn("end_time=200", first_url)
        self.assertIn("page_token=next-page", second_url)

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_create_docx_document_returns_document_id(self, post_json, _token) -> None:
        post_json.return_value = {
            "code": 0,
            "data": {"document": {"document_id": "doxcn_1", "title": "聊天归档"}},
        }

        document = feishu.create_docx_document("cli_test", "secret", "聊天归档", "fldcn_1")

        self.assertEqual(document["document_id"], "doxcn_1")
        url, payload = post_json.call_args.args[:2]
        self.assertIn("/open-apis/docx/v1/documents", url)
        self.assertEqual(payload, {"title": "聊天归档", "folder_token": "fldcn_1"})

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_append_docx_blocks_writes_children(self, post_json, _token) -> None:
        post_json.return_value = {"code": 0, "data": {}}
        blocks = [{"block_type": 2, "text": {"elements": [], "style": {}}}]

        written = feishu.append_docx_blocks("cli_test", "secret", "doxcn_1", blocks)

        self.assertEqual(written, 1)
        url, payload = post_json.call_args.args[:2]
        self.assertIn("/documents/doxcn_1/blocks/doxcn_1/children", url)
        self.assertEqual(payload["children"], blocks)

    @patch("app.feishu.time.sleep")
    @patch("app.feishu._pace_docx_write")
    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_append_docx_blocks_retries_rate_limit(self, post_json, _token, _pace, sleep) -> None:
        post_json.side_effect = [
            {"code": 99991400, "msg": "request trigger frequency limit"},
            {"code": 0, "data": {}},
        ]
        blocks = [{"block_type": 2, "text": {"elements": [], "style": {}}}]

        written = feishu.append_docx_blocks("cli_test", "secret", "doxcn_1", blocks)

        self.assertEqual(written, 1)
        self.assertEqual(post_json.call_count, 2)
        sleep.assert_called_once()

    @patch("app.feishu._tenant_access_token", return_value="tenant-token")
    @patch("app.feishu._post_json")
    def test_bitable_creation_and_record_batch(self, post_json, _token) -> None:
        post_json.side_effect = [
            {"code": 0, "data": {"app": {"app_token": "bascn_1", "url": "https://example.test/base/bascn_1"}}},
            {"code": 0, "data": {"table_id": "tbl_1"}},
            {"code": 0, "data": {"records": [{"record_id": "rec_1"}]}},
        ]

        app = feishu.create_bitable_app("cli_test", "secret", "聊天归档")
        table_id = feishu.create_bitable_table(
            "cli_test", "secret", "bascn_1", "聊天归档记录", [("分类", 1)]
        )
        written = feishu.batch_create_bitable_records(
            "cli_test",
            "secret",
            "bascn_1",
            table_id,
            [{"fields": {"分类": "风险告警"}}],
        )

        self.assertEqual(app["app_token"], "bascn_1")
        self.assertEqual(table_id, "tbl_1")
        self.assertEqual(written, 1)
        self.assertIn("/open-apis/bitable/v1/apps", post_json.call_args_list[0].args[0])
        self.assertIn("/tables", post_json.call_args_list[1].args[0])
        self.assertIn("/records/batch_create", post_json.call_args_list[2].args[0])

    @patch("app.feishu._post_json")
    def test_tenant_access_token_is_cached(self, post_json) -> None:
        post_json.return_value = {"code": 0, "tenant_access_token": "token-1", "expire": 7200}
        first = feishu._tenant_access_token("cli_cache", "secret-cache")
        second = feishu._tenant_access_token("cli_cache", "secret-cache")
        self.assertEqual(first, "token-1")
        self.assertEqual(second, "token-1")
        self.assertEqual(post_json.call_count, 1)

    def test_webhook_mask_hides_value(self) -> None:
        masked = feishu.mask_webhook("https://open.feishu.cn/open-apis/bot/v2/hook/abcdef123456")
        self.assertIn("已隐藏", masked)
        self.assertNotIn("abcdef123456", masked)

    def test_secret_mask_hides_value(self) -> None:
        self.assertEqual(feishu.mask_secret(""), "未配置")
        self.assertEqual(feishu.mask_secret("secret"), "已配置（已隐藏）")


if __name__ == "__main__":
    unittest.main()
