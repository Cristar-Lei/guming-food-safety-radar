from __future__ import annotations

import importlib.util
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch


HAVE_FLASK = importlib.util.find_spec("flask") is not None


@unittest.skipUnless(HAVE_FLASK, "Flask 未安装，跳过模板解析测试")
class WebTemplateTest(unittest.TestCase):
    def test_templates_have_no_demo_or_vendor_branding(self) -> None:
        templates = Path(__file__).resolve().parent.parent / "app" / "templates"
        for path in templates.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            with self.subTest(template=path.name):
                self.assertNotIn("模拟", text)
                self.assertNotIn("Codex", text)
                self.assertNotIn("codex", text)

    def test_all_templates_parse(self) -> None:
        from app.web import create_app

        app = create_app()
        root = Path(__file__).resolve().parent.parent / "app" / "templates"
        names = sorted(path.name for path in root.glob("*.html"))
        self.assertGreaterEqual(len(names), 10)
        for name in names:
            with self.subTest(template=name):
                app.jinja_env.get_template(name)

    def test_brand_links_back_to_dashboard(self) -> None:
        from flask import render_template

        from app.web import create_app

        app = create_app()
        with app.test_request_context("/admin/stores"):
            html = render_template("base.html")

        self.assertIn('class="brand" href="/"', html)
        self.assertIn("奶茶门店食安风险雷达", html)
        self.assertIn("门店食安风险监测", html)

    def test_dashboard_no_longer_exposes_city_preview(self) -> None:
        template = Path(__file__).resolve().parent.parent / "app" / "templates" / "dashboard.html"
        text = template.read_text(encoding="utf-8")

        self.assertNotIn("按城市预览", text)
        self.assertNotIn("url_for('preview')", text)

    def test_settings_template_renders_app_bot_fields(self) -> None:
        from flask import render_template

        from app.web import create_app

        app = create_app()
        status = {
            "mode": "app",
            "mode_label": "飞书应用机器人",
            "app_id": "cli_test",
            "chat_id": "oc_group",
            "app_id_configured": True,
            "app_secret_configured": True,
            "chat_id_configured": True,
            "app_configured": True,
            "app_missing": [],
            "app_source": "database",
            "webhook_configured": False,
            "webhook_source": "none",
            "source": "database",
            "configured": True,
            "target_mode": "app",
            "label": "飞书应用机器人",
            "error": None,
        }
        values = {
            "feishu_send_mode": "app",
            "feishu_app_id": "cli_test",
            "feishu_chat_id": "oc_group",
            "feishu_at_open_id": "",
            "report_top_n": "5",
            "realtime_interval_value": "2",
            "realtime_interval_unit": "hours",
            "realtime_quiet_interval_value": "10",
            "realtime_quiet_interval_unit": "minutes",
            "realtime_quiet_enabled": "1",
            "realtime_quiet_start": "22:00:00",
            "realtime_quiet_end": "08:00:00",
            "agent_enabled": "1",
            "agent_timeout_seconds": "180",
            "chat_archive_enabled": "1",
            "chat_archive_time": "23:30:00",
            "chat_archive_folder_token": "",
            "chat_archive_bitable_name": "奶茶门店聊天归档",
        }
        agent_status = {
            "enabled": True,
            "configured": True,
            "model": "deepseek-flash",
            "model_provider": "local_proxy",
            "model_reasoning_effort": "high",
            "model_source": "模型配置文件",
            "codex_home": "/codex-home",
            "codex_config_path": "/codex-home/config.toml",
            "codex_config_exists": True,
            "timeout_seconds": 180,
            "codex_bin": "/usr/local/bin/codex",
            "workspace": "/app",
            "memory_dir": "/app/runtime/memory",
            "sandbox": "read-only",
            "source": "database+model-config",
            "error": "",
        }
        with app.test_request_context("/admin/settings"):
            html = render_template("settings.html", values=values, feishu_status=status, agent_status=agent_status)
        self.assertIn("feishu_app_id", html)
        self.assertIn("feishu_app_secret", html)
        self.assertIn("oc_group", html)
        self.assertIn("获取机器人所在群", html)
        self.assertIn("归档到指定飞书文件夹", html)
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('name="chat_archive_template_file"', html)
        self.assertIn("归档 Markdown 示例", html)
        self.assertNotIn("agent_model", html)
        self.assertIn("模型配置文件", html)
        self.assertIn("deepseek-flash", html)
        self.assertIn("local_proxy", html)
        self.assertIn("检查 AI 分析服务", html)
        self.assertIn('name="chat_archive_time"', html)
        self.assertIn('name="daily_push_time"', html)
        self.assertIn('name="daily_push_enabled"', html)
        self.assertIn("每日推送", html)
        self.assertEqual(html.count(">保存设置<"), 5)
        self.assertIn("聊天归档与云文档", html)
        self.assertIn("立即归档", html)
        self.assertIn("多维表格", html)
        self.assertIn("read-only", html)
        self.assertIn('name="realtime_interval_value"', html)
        self.assertIn('name="realtime_interval_unit"', html)
        self.assertIn('name="realtime_quiet_interval_value"', html)
        self.assertIn('name="realtime_quiet_interval_unit"', html)
        self.assertIn('name="realtime_quiet_enabled"', html)
        self.assertIn('name="realtime_quiet_start"', html)
        self.assertIn('name="realtime_quiet_end"', html)
        self.assertIn("静默时段", html)
        self.assertIn('value="hours" selected', html)
        self.assertIn("奶茶门店食安风险雷达", html)
        self.assertNotIn("Codex", html)
        self.assertNotIn("模拟", html)

    def test_primary_daily_schedule_merges_legacy_schedules(self) -> None:
        from datetime import time
        from unittest.mock import call

        from app import web

        conn = object()
        with (
            patch("app.web.db.fetch_one", return_value={"id": 7}),
            patch("app.web.db.execute") as execute,
        ):
            web._save_primary_daily_schedule(conn, time(8, 30), 1)

        self.assertEqual(execute.call_count, 2)
        self.assertEqual(execute.call_args_list[0], call(conn, "DELETE FROM push_schedules WHERE id <> %s", (7,)))
        self.assertEqual(execute.call_args_list[1].args[2], ("每日城市食安日报", time(8, 30), 1, 7))

    def test_areas_template_renders_four_level_hierarchy(self) -> None:
        from datetime import date

        from flask import render_template

        from app import regions
        from app.web import _group_rows_by_city, create_app

        app = create_app()
        labels = [
            "华东-江苏-南京-鼓楼",
            "华东-江苏-苏州-姑苏",
            "华东-浙江-杭州-拱墅",
            "华东-浙江-宁波-海曙",
            "华东-上海-上海-浦东",
        ]
        items = []
        for index, label in enumerate((labels[2], labels[0]), start=1):
            parts = regions.split_region_label(label)
            city = "杭州" if index == 1 else "南京"
            items.append(
                {
                    "id": index,
                    "name": f"奶茶门店{city}演示店",
                    "store_code": f"GM{index:03d}",
                    "region": label,
                    "region_label": parts.label,
                    "region_path": regions.display_path(parts),
                    "region_issues": regions.region_issues(label),
                    "address": f"{city}演示路{index}号",
                    "risk_level": "high",
                    "risk_score": 60,
                }
            )
        with app.test_request_context("/admin/areas"):
            html = render_template(
                "areas.html",
                selected={"macro": "华东", "province": "浙江", "city": "杭州", "district": "拱墅"},
                scope_path="华东 / 浙江省 / 杭州市 / 拱墅区",
                scope_options=regions.scope_options(labels, "华东"),
                district_options=regions.scope_districts(labels, "华东", "浙江", "杭州"),
                item_groups=_group_rows_by_city(items, "region"),
                item_count=len(items),
                report_date=date(2026, 12, 6),
                region_issue_count=0,
            )
        self.assertIn("区域视图", html)
        self.assertIn("大区", html)
        self.assertIn("城市", html)
        self.assertIn("江苏省", html)
        self.assertIn("南京市", html)
        self.assertIn("杭州市", html)
        self.assertIn("拱墅区", html)
        self.assertNotIn("南京省", html)

    def test_recipients_template_renders_prefix_mapping(self) -> None:
        from flask import render_template

        from app import recipients, regions
        from app.web import _group_rows_by_city, create_app

        app = create_app()
        rows = [
            {
                "id": 1,
                "prefix": "华东-浙江-杭州-拱墅",
                "display_name": "杭州拱墅区",
                "match_field": "region",
                "open_id": "ou_wang",
                "enabled": 1,
            }
        ]
        members = [
            {
                "id": 9,
                "name": "杭州拱墅区王敏",
                "member_id": "ou_wang",
                "open_id": "ou_wang",
                "user_id": "",
                "id_type": "open_id",
                "synced_at": None,
            }
        ]
        with app.test_request_context("/admin/recipients"):
            html = render_template(
                "recipients.html",
                recipients=rows,
                all_recipients=rows,
                recipient_groups=[
                    {
                        **_group_rows_by_city(rows, "prefix")[0],
                        "bound_count": 1,
                        "missing_count": 0,
                    }
                ],
                match_fields=recipients.MATCH_FIELD_LABELS,
                group_members=members,
                chat_id="oc_group",
                missing_open_ids=0,
                scope_options=regions.scope_options((row["prefix"] for row in rows), ""),
                selected_scope={"macro": "", "city": ""},
            )
        self.assertIn("华东-浙江-杭州-拱墅", html)
        self.assertIn("杭州拱墅区", html)
        self.assertIn("区域负责人", html)
        self.assertIn("可真实 @", html)
        self.assertIn("飞书群成员目录", html)
        self.assertIn("手动绑定", html)

    def test_group_rows_by_city_merges_districts_and_filters_scope(self) -> None:
        from app.web import _group_rows_by_city, _scope_rows

        rows = [
            {"id": 1, "region": "华东-浙江-杭州-拱墅", "name": "拱墅店"},
            {"id": 2, "region": "华东-浙江-杭州-西湖", "name": "西湖店"},
            {"id": 3, "region": "华东-浙江-宁波-海曙", "name": "海曙店"},
            {"id": 4, "region": "西北-陕西-西安-雁塔", "name": "雁塔店"},
        ]

        groups = _group_rows_by_city(rows, "region")
        by_city = {group["key"]: group for group in groups}

        self.assertEqual(
            set(by_city),
            {"华东-浙江-杭州", "华东-浙江-宁波", "西北-陕西-西安"},
        )
        self.assertEqual(by_city["华东-浙江-杭州"]["city_label"], "杭州市")
        self.assertEqual([row["id"] for row in by_city["华东-浙江-杭州"]["rows"]], [1, 2])

        hangzhou = _scope_rows(rows, "region", "华东", "杭州")
        self.assertEqual([row["id"] for row in hangzhou], [1, 2])
        east = _scope_rows(rows, "region", "华东", "")
        self.assertEqual([row["id"] for row in east], [1, 2, 3])

    def test_stores_template_renders_city_scope_buttons_and_groups(self) -> None:
        from flask import render_template

        from app import regions
        from app.web import _group_rows_by_city, create_app

        app = create_app()
        stores = [
            {
                "id": 1,
                "store_code": "GM001",
                "name": "奶茶门店杭州拱墅店",
                "city": "杭州",
                "region": "华东-浙江-杭州-拱墅",
                "address": "拱墅路 1 号",
                "manager_name": "李强",
                "manager_open_id": "ou_gongshu",
                "supervisor_name": "王敏",
                "supervisor_open_id": "ou_supervisor",
                "status": "active",
            },
            {
                "id": 2,
                "store_code": "GM002",
                "name": "奶茶门店杭州西湖店",
                "city": "杭州",
                "region": "华东-浙江-杭州-西湖",
                "address": "西湖路 2 号",
                "manager_name": "王敏",
                "manager_open_id": "ou_xihu",
                "supervisor_name": "赵磊",
                "supervisor_open_id": "ou_supervisor_2",
                "status": "active",
            },
        ]

        with app.test_request_context("/admin/stores?macro=华东&city=杭州"):
            html = render_template(
                "stores.html",
                stores=stores,
                store_groups=_group_rows_by_city(stores, "region"),
                scope_options=regions.scope_options((row["region"] for row in stores), "华东"),
                selected_scope={"macro": "华东", "city": "杭州"},
                total_stores=2,
            )

        self.assertIn("大区", html)
        self.assertIn("城市", html)
        self.assertIn("杭州市", html)
        self.assertIn("GM001", html)
        self.assertIn("GM002", html)
        self.assertIn("本城市新增门店", html)

    def test_recipient_form_selects_synced_member_instead_of_open_id(self) -> None:
        from flask import render_template

        from app import recipients
        from app.web import create_app

        app = create_app()
        recipient = {
            "id": 1,
            "prefix": "华东-浙江-杭州-拱墅",
            "display_name": "杭州拱墅区",
            "match_field": "region",
            "open_id": "ou_wang",
            "enabled": 1,
        }
        members = [
            {
                "id": 9,
                "name": "杭州拱墅区王敏",
                "member_id": "ou_wang",
                "open_id": "ou_wang",
                "user_id": "",
                "id_type": "open_id",
                "synced_at": None,
            }
        ]

        with app.test_request_context("/admin/recipients/1/edit"):
            html = render_template(
                "recipient_form.html",
                recipient=recipient,
                match_fields=recipients.MATCH_FIELD_LABELS,
                group_members=members,
                title="编辑区域负责人",
            )

        self.assertIn('name="member_open_id"', html)
        self.assertNotIn('name="open_id"', html)
        self.assertIn("杭州拱墅区王敏", html)
        self.assertIn("不需要你填写", html)
        self.assertIn('value="ou_wang" selected', html)


    def test_risk_panel_renders_level_and_region_filters(self) -> None:
        from datetime import date, datetime

        from flask import render_template

        from app import regions
        from app.rules import HANDLING_LABELS
        from app.web import _group_rows_by_city, create_app

        app = create_app()
        items = [
            {
                "id": 1,
                "store_id": 1,
                "score_date": date(2026, 12, 6),
                "level": "severe",
                "score": 95,
                "store_code": "GM001",
                "store_name": "奶茶门店杭州西湖店",
                "region": "华东-浙江-杭州-西湖",
                "ai_suggestions": '["立即停用并封存相关原料"]',
                "ai_source": "ai",
                "ai_kind": "realtime",
                "ai_updated_at": datetime(2026, 12, 6, 21, 0),
                "complaint_count": 2,
                "handling_status": "processing",
                "handling_note": "已封存相关批次",
                "handler_name": "张店长",
                "handled_at": datetime(2026, 12, 6, 20, 30),
                "has_ai": True,
                "ai_items": ["立即停用并封存相关原料"],
            }
        ]
        with app.test_request_context("/admin/risks"):
            html = render_template(
                "risks.html",
                items=items,
                item_groups=_group_rows_by_city(items, "region"),
                stats={"records": 1, "stores": 1, "ai_ready": 1, "open": 1},
                level_counts={"severe": 1, "high": 0, "medium": 0, "low": 0},
                level_order=("severe", "high", "medium", "low"),
                level_filter="",
                date_filter="2026-12-06",
                date_options=["2026-12-06"],
                scope_options=regions.scope_options((item["region"] for item in items), "华东"),
                selected_scope={"macro": "华东", "city": "杭州"},
                handling_labels=HANDLING_LABELS,
                insight_status={
                    "running": True,
                    "interval_seconds": 30,
                    "last_tick_at": datetime(2026, 12, 6, 21, 30),
                    "last_error": None,
                    "last_generated": 2,
                    "pending": 3,
                },
            )

        self.assertIn("风险面板", html)
        self.assertIn("严重风险", html)
        self.assertIn("低风险", html)
        self.assertIn("大区", html)
        self.assertIn("城市", html)
        self.assertIn('type="date"', html)
        self.assertIn("date-filter-box", html)
        self.assertIn("全部日期", html)
        self.assertLess(
            html.index('<span class="scope-label">数据日期</span>'),
            html.index('<span class="scope-label">等级</span>'),
        )
        self.assertIn("查看详情", html)
        self.assertIn("AI 建议", html)
        self.assertIn("处理中", html)
        self.assertIn("投诉 2 条", html)
        self.assertNotIn("正常", html)

    def test_dashboard_numbers_multiple_suggestions_but_not_single(self) -> None:
        from datetime import datetime

        from flask import render_template

        from app import charts
        from app.rules import Finding, Report, StoreRisk
        from app.web import create_app

        app = create_app()
        day = date(2026, 12, 6)
        risks = [
            StoreRisk(
                1,
                "奶茶门店杭州拱墅店",
                day,
                70,
                "high",
                [Finding("temperature_high", "high", "冰箱温度超标", "连续 55 分钟超过 8°C")],
                ["建议一", "建议二"],
            ),
            StoreRisk(
                2,
                "奶茶门店杭州西湖店",
                day,
                40,
                "medium",
                [],
                ["唯一建议"],
            ),
        ]
        report = Report(
            report_date=day,
            total_stores=2,
            counts={"severe": 0, "high": 1, "medium": 1, "low": 0, "normal": 0},
            top_risks=risks,
            generated_at=datetime(2026, 12, 6, 22, 0),
        )
        with app.test_request_context("/"):
            html = render_template(
                "dashboard.html",
                report=report,
                stats={"stores": 2, "readings": 100, "batches": 6, "complaints": 1},
                simulator_status={
                    "enabled": True,
                    "window_active": True,
                    "interval_seconds": 600,
                    "window_start": "2026-12-05",
                    "window_end": "2026-12-13",
                    "last_tick_at": datetime(2026, 12, 6, 22, 0),
                },
                staleness_days=0,
                region_issue_count=0,
                feishu_status={"error": None, "configured": True, "label": "飞书应用机器人", "source": "database"},
                schedules=[],
                scheduler_status={
                    "running": True,
                    "interval_seconds": 5,
                    "last_tick_at": datetime(2026, 12, 6, 22, 0),
                    "last_realtime_check": datetime(2026, 12, 6, 22, 0),
                },
                runs=[],
                realtime_enabled=True,
                realtime_interval=60,
                recent_alerts=[],
                dashboard_charts=[
                    charts.build_risk_level_chart(
                        {"severe": 0, "high": 1, "medium": 1, "low": 0, "normal": 0}
                    )
                ],
            )

        self.assertIn("今日风险等级分布", html)
        self.assertIn("<svg", html)
        self.assertIn('<span class="item-index">1、</span>建议一', html)
        self.assertIn('<span class="item-index">2、</span>建议二', html)
        self.assertNotIn('<span class="item-index">1、</span>唯一建议', html)

    def test_risk_detail_renders_ai_advice_and_handling(self) -> None:
        from datetime import date, datetime

        from flask import render_template

        from app import charts
        from app.rules import Reading
        from app.web import create_app

        app = create_app()
        item = {
            "id": 1,
            "store_id": 1,
            "score_date": date(2026, 12, 6),
            "level": "severe",
            "score": 95,
            "store_code": "GM001",
            "store_name": "奶茶门店杭州西湖店",
            "region": "华东-浙江-杭州-西湖",
            "address": "西湖演示路 1 号",
            "manager_name": "王敏",
            "supervisor_name": "张店长",
            "handling_status": "processing",
            "handling_label": "处理中",
            "handling_note": "已封存相关批次，等待区域经理复核",
            "handler_name": "张店长",
            "handled_at": datetime(2026, 12, 6, 20, 30),
            "verified_at": None,
            "findings": [
                {
                    "rule": "temperature_high",
                    "title": "冰箱温度持续超过 8°C",
                    "detail": "02:10–03:05 连续 55 分钟最高 9.8°C",
                    "evidence": {"threshold_c": 8.0},
                }
            ],
            "rule_suggestions": ["检查冰箱并转移原料"],
            "ai_items": [
                "立即停用并封存相关原料，30 分钟内上报区域经理",
                "复核同批次原料并联系相关顾客",
            ],
            "ai_analysis": "凌晨冰箱温度连续 55 分钟超过 8°C，最高达到 9.8°C；同时鲜奶批次临期且收到 2 条发酸投诉，属于温控与效期叠加风险。",
            "ai_summary": "高温与食安投诉叠加，建议立即处置。",
            "ai_source": "ai",
            "ai_kind": "realtime",
            "ai_updated_at": datetime(2026, 12, 6, 21, 0),
            "evidence": {"temperature_high": {"threshold_c": 8.0}},
        }
        with app.test_request_context("/admin/risks/1"):
            html = render_template(
                "risk_detail.html",
                item=item,
                complaints=[
                    {
                        "complaint_date": date(2026, 12, 6),
                        "complaint_type": "发酸",
                        "count": 2,
                        "refund_amount": 36.0,
                        "batch_id": "B20261206",
                        "summary": "顾客反馈饮品有明显酸味",
                    }
                ],
                cited_findings=item["findings"],
                detail_charts=[
                    charts.build_temperature_detail_chart(
                        [
                            Reading(datetime(2026, 12, 6, 1, 0), 9.8),
                            Reading(datetime(2026, 12, 6, 1, 30), 9.5),
                        ],
                        date(2026, 12, 6),
                    )
                ],
                back_url="/admin/risks",
            )

        self.assertIn("风险详情", html)
        self.assertIn("当日传感器温度曲线", html)
        self.assertIn("<svg", html)
        self.assertIn("风险证据", html)
        self.assertIn("异常数据分析", html)
        self.assertIn("异常数据明细", html)
        self.assertIn("仅展示 AI 分析引用到的异常数据", html)
        self.assertIn("凌晨冰箱温度连续 55 分钟超过 8°C", html)
        self.assertNotIn("温度异常读数", html)
        self.assertNotIn("临期 / 过期批次", html)
        self.assertNotIn("点检记录", html)
        self.assertIn("AI 建议", html)
        self.assertIn("立即停用并封存相关原料", html)
        self.assertIn("1、", html)
        self.assertIn("2、", html)
        self.assertIn("已封存相关批次", html)
        self.assertIn("投诉信息", html)
        self.assertIn("顾客反馈饮品有明显酸味", html)
        self.assertIn("后台自动生成", html)
        self.assertNotIn("生成 AI 建议", html)

        single_item = dict(item)
        single_item["ai_analysis"] = "仅有一条异常分析。"
        single_item["ai_items"] = ["仅有一条 AI 建议"]
        single_item["rule_suggestions"] = ["仅有一条规则建议"]
        with app.test_request_context("/admin/risks/1"):
            single_html = render_template(
                "risk_detail.html",
                item=single_item,
                complaints=[],
                cited_findings=[],
                back_url="/admin/risks",
            )
        self.assertIn("仅有一条异常分析", single_html)
        self.assertNotIn("1、", single_html)

    def test_risk_detail_shows_rule_fallback_when_ai_analysis_is_missing(self) -> None:
        from app.web import create_app

        app = create_app()
        app.config["TESTING"] = True
        row = {
            "id": 1,
            "store_id": 1,
            "score_date": date(2026, 12, 6),
            "level": "high",
            "score": 70,
            "reasons": '[{"rule": "temperature_high", "title": "冰箱温度超标", "detail": "连续 55 分钟超过 8°C"}]',
            "evidence": "{}",
            "suggestions": '["立即核查冰箱和原料"]',
            "ai_suggestions": None,
            "ai_analysis": None,
            "ai_summary": None,
            "ai_source": "",
            "ai_kind": "",
            "ai_updated_at": None,
            "store_code": "GM001",
            "store_name": "奶茶门店杭州西湖店",
            "region": "华东-浙江-杭州-西湖",
            "address": "杭州西湖区人民路 1 号",
            "manager_name": "王敏",
            "manager_open_id": "",
            "supervisor_name": "张店长",
            "supervisor_open_id": "",
            "handling_status": "none",
            "handling_note": "",
            "handler_name": "",
            "handled_at": None,
            "verified_at": None,
        }
        complaints = [
            {
                "complaint_date": date(2026, 12, 6),
                "complaint_type": "发酸",
                "count": 2,
                "refund_amount": 36.0,
                "batch_id": "B001",
                "summary": "顾客反馈饮品发酸",
            }
        ]
        def fetch_all(_conn, sql, _params=None):
            if "FROM after_sales" in sql:
                return complaints
            return []

        with (
            patch("app.web.db.connect", return_value=Mock()),
            patch("app.web.db.fetch_one", return_value=row),
            patch("app.web.db.fetch_all", side_effect=fetch_all),
        ):
            response = app.test_client().get("/admin/risks/1")

        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("冰箱温度超标", html)
        self.assertIn("当前展示规则分析", html)
        self.assertIn("立即核查冰箱和原料", html)
        self.assertIn("异常数据明细", html)
        self.assertIn("仅展示 AI 分析引用到的异常数据", html)
        self.assertNotIn("AI 正在分析这条异常", html)

    def test_split_numbered_items_handles_analysis_and_advice_text(self) -> None:
        from app.web import _split_numbered_items

        self.assertEqual(
            _split_numbered_items("冷藏温度超标；批次临期。建议立即复核。"),
            ["冷藏温度超标", "批次临期", "建议立即复核"],
        )
        self.assertEqual(
            _split_numbered_items(["1. 停用相关批次", "2、联系区域经理"]),
            ["停用相关批次", "联系区域经理"],
        )

    def test_cited_findings_keeps_only_anomalies_referenced_by_analysis(self) -> None:
        from app.web import _cited_findings

        findings = [
            {
                "rule": "temperature_high",
                "title": "冰箱温度持续超过 8°C",
                "detail": "02:10–03:05 连续 55 分钟最高 9.8°C",
            },
            {
                "rule": "expiry_high",
                "title": "批次临期或已过期",
                "detail": "批次 B20261206（鲜奶）剩余效期 4.0 小时",
            },
            {
                "rule": "check_missing",
                "title": "冰箱温度点检记录缺失",
                "detail": "当日未完成冰箱温度点检",
            },
        ]

        temperature_only = _cited_findings(
            "凌晨冰箱温度连续 55 分钟超过 8°C，最高 9.8°C，建议立即检查制冷设备。",
            findings,
        )
        self.assertEqual([item["rule"] for item in temperature_only], ["temperature_high"])

        temperature_and_expiry = _cited_findings(
            "冰箱温度超标，同时鲜奶批次临期，属于温控与效期叠加风险。",
            findings,
        )
        self.assertEqual(
            [item["rule"] for item in temperature_and_expiry],
            ["temperature_high", "expiry_high"],
        )


if __name__ == "__main__":
    unittest.main()
