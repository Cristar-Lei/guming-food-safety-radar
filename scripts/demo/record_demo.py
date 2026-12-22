#!/usr/bin/env python3
"""Record Guming food-safety radar screenshots and a narrated-style walkthrough video."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = PROJECT_ROOT / "demo"
SCREENSHOT_DIR = OUTPUT_DIR / "screenshots"
VIDEO_NAME = "guming-full-demo"
VIEWPORT = {"width": 1920, "height": 1080}
APP_ZOOM = 1.15
DEFAULT_BASE_URL = "http://127.0.0.1:8088"

OVERLAY_SCRIPT = r"""
(() => {
  const ZOOM = 1.15;

  const install = () => {
    if (document.getElementById("guming-demo-hud")) return;

    document.body.style.zoom = String(ZOOM);

    const cursor = document.createElement("div");
    cursor.id = "guming-demo-cursor";
    cursor.innerHTML = `
      <svg viewBox="0 0 20 28" aria-hidden="true">
        <path d="M2 2 L2 22 L7.2 17.4 L10.7 25 L14 23.4 L10.6 16.1 L17 16.2 Z" />
      </svg>
    `;

    const click = document.createElement("div");
    click.id = "guming-demo-click";

    const hud = document.createElement("div");
    hud.id = "guming-demo-hud";
    hud.innerHTML = `
      <div class="gm-hud-brand">
        <span class="gm-hud-mark">茶</span>
        <span>
          <b>食安雷达</b>
          <small>FOOD SAFETY RADAR</small>
        </span>
      </div>
      <div class="gm-hud-divider"></div>
      <div class="gm-hud-copy">
        <div class="gm-hud-top">
          <span class="gm-hud-step">01 / 10</span>
          <span class="gm-hud-title">仪表盘总览</span>
        </div>
        <div class="gm-hud-subtitle">50 家模拟门店 · 72,000 条 IoT 温度读数 · 五级风险规则</div>
      </div>
      <div class="gm-hud-track"><i></i></div>
    `;

    const intro = document.createElement("div");
    intro.id = "guming-demo-intro";
    intro.innerHTML = `
      <div class="gm-intro-inner">
        <div class="gm-intro-kicker">FOOD SAFETY RADAR · LOCAL AGENT DEMO</div>
        <h1>门店食安风险雷达</h1>
        <p class="gm-intro-lead">从 72,000 条 IoT 温度读数出发，用五级风险规则、Codex 分析 Agent 和飞书城市日报，把食安异常提前变成可处置的行动。</p>
        <div class="gm-intro-chips">
          <span>50 家模拟门店</span><i>→</i><span>五维风险评分</span><i>→</i><span>证据链详情</span><i>→</i><span>城市日报预览</span>
        </div>
        <div class="gm-intro-foot">异常识别 · AI 分析 · 处置建议 · 飞书推送 · 全流程留痕</div>
      </div>
    `;

    const style = document.createElement("style");
    style.id = "guming-demo-style";
    style.textContent = `
      #guming-demo-hud, #guming-demo-cursor, #guming-demo-click, #guming-demo-intro {
        box-sizing: border-box;
        pointer-events: none !important;
        font-family: "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "PingFang SC", sans-serif;
      }
      #guming-demo-hud {
        position: fixed;
        left: 50%;
        bottom: 18px;
        transform: translateX(-50%) translateY(8px);
        z-index: 2147483646;
        display: flex;
        align-items: center;
        gap: 16px;
        width: min(1040px, calc(100vw - 80px));
        min-height: 70px;
        padding: 12px 20px 16px;
        color: #f5fbf9;
        background: linear-gradient(135deg, rgba(8, 22, 34, .96), rgba(11, 48, 55, .94));
        border: 1px solid rgba(76, 219, 184, .30);
        border-radius: 16px;
        box-shadow: 0 18px 48px rgba(4, 16, 24, .38);
        backdrop-filter: blur(16px);
        opacity: 0;
        transition: opacity .24s ease, transform .24s ease;
      }
      #guming-demo-hud.is-visible {
        opacity: 1;
        transform: translateX(-50%) translateY(0);
      }
      .gm-hud-brand { display: flex; align-items: center; gap: 10px; flex: 0 0 auto; }
      .gm-hud-mark {
        width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center;
        color: #052e16; font-weight: 900; font-size: 21px;
        background: linear-gradient(135deg, #5eead4, #38bdf8);
        box-shadow: 0 8px 24px rgba(45, 212, 191, .28);
      }
      .gm-hud-brand b { display: block; font-size: 17px; letter-spacing: .02em; }
      .gm-hud-brand small { display: block; margin-top: 1px; color: rgba(165, 243, 252, .72); font-size: 10px; letter-spacing: .12em; }
      .gm-hud-divider { width: 1px; height: 36px; background: rgba(125, 211, 252, .18); }
      .gm-hud-copy { min-width: 0; flex: 1; }
      .gm-hud-top { display: flex; align-items: center; gap: 10px; min-width: 0; }
      .gm-hud-step {
        flex: 0 0 auto; padding: 3px 8px; border-radius: 999px;
        background: rgba(45, 212, 191, .14); border: 1px solid rgba(94, 234, 212, .30);
        color: #99f6e4; font-weight: 800; font-size: 12px; letter-spacing: .08em;
      }
      .gm-hud-title { color: #ffffff; font-size: 18px; font-weight: 800; letter-spacing: .01em; white-space: nowrap; }
      .gm-hud-subtitle {
        margin-top: 3px; color: rgba(210, 231, 238, .72); font-size: 12px;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      }
      .gm-hud-track {
        position: absolute; left: 20px; right: 20px; bottom: 8px; height: 3px;
        border-radius: 999px; overflow: hidden; background: rgba(255, 255, 255, .10);
      }
      .gm-hud-track i {
        display: block; width: 10%; height: 100%; border-radius: inherit;
        background: linear-gradient(90deg, #2dd4bf, #fbbf24);
        transition: width .35s ease;
      }

      #guming-demo-cursor {
        position: fixed; left: -100px; top: -100px; z-index: 2147483647;
        width: 22px; height: 31px; opacity: 0;
        filter: drop-shadow(0 4px 9px rgba(0,0,0,.32));
        transition: opacity .16s ease, transform .08s ease;
      }
      #guming-demo-cursor.is-visible { opacity: 1; }
      #guming-demo-cursor.is-down { transform: scale(.88); }
      #guming-demo-cursor svg { display: block; width: 100%; height: 100%; }
      #guming-demo-cursor path { fill: #0f172a; stroke: #ffffff; stroke-width: 1.5; stroke-linejoin: round; }

      #guming-demo-click {
        position: fixed; left: -100px; top: -100px; z-index: 2147483645;
        width: 18px; height: 18px; margin: -9px 0 0 -9px; border-radius: 50%;
        border: 2px solid rgba(37, 99, 235, .85); opacity: 0;
      }
      #guming-demo-click.is-active { animation: gmClick .55s ease-out; }
      @keyframes gmClick {
        0% { opacity: .95; transform: scale(.45); box-shadow: 0 0 0 0 rgba(37, 99, 235, .38); }
        100% { opacity: 0; transform: scale(2.7); box-shadow: 0 0 0 16px rgba(37, 99, 235, 0); }
      }

      #guming-demo-intro {
        position: fixed; inset: 0; z-index: 2147483644;
        display: grid; place-items: center;
        background:
          radial-gradient(circle at 19% 26%, rgba(45, 212, 191, .24), transparent 34%),
          radial-gradient(circle at 81% 74%, rgba(251, 191, 36, .16), transparent 32%),
          linear-gradient(135deg, #06131e 0%, #0a2029 48%, #07131d 100%);
        opacity: 0; visibility: hidden; transition: opacity .42s ease, visibility .42s ease;
      }
      #guming-demo-intro::before {
        content: ""; position: absolute; inset: 0;
        background-image: linear-gradient(rgba(148, 163, 184, .055) 1px, transparent 1px),
                          linear-gradient(90deg, rgba(148, 163, 184, .055) 1px, transparent 1px);
        background-size: 50px 50px;
        mask-image: linear-gradient(to bottom, rgba(0,0,0,.9), rgba(0,0,0,.35));
      }
      #guming-demo-intro.is-visible { opacity: 1; visibility: visible; }
      .gm-intro-inner { position: relative; width: min(1140px, 82vw); text-align: center; }
      .gm-intro-kicker { color: #7dd3fc; font-size: 15px; font-weight: 800; letter-spacing: .24em; }
      .gm-intro-inner h1 {
        margin: 22px 0 20px; color: #ffffff; font-size: 72px; line-height: 1.12;
        letter-spacing: -.045em; text-shadow: 0 18px 55px rgba(0, 0, 0, .38);
      }
      .gm-intro-lead { margin: 0 auto; max-width: 900px; color: rgba(226, 242, 247, .82); font-size: 23px; line-height: 1.7; }
      .gm-intro-chips { display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 11px; margin-top: 34px; }
      .gm-intro-chips span {
        padding: 10px 17px; border-radius: 999px; color: #e8fffb; font-size: 14px; font-weight: 700;
        background: rgba(45, 212, 191, .11); border: 1px solid rgba(94, 234, 212, .30);
      }
      .gm-intro-chips i { color: #fbbf24; font-style: normal; font-weight: 900; }
      .gm-intro-foot { margin-top: 36px; color: rgba(203, 225, 233, .52); font-size: 14px; letter-spacing: .18em; font-weight: 700; }
    `;

    document.head.appendChild(style);
    document.body.append(hud, cursor, click, intro);

    let introTimer = null;

    window.__demoSetStep = (step, total, title, subtitle) => {
      hud.classList.add("is-visible");
      hud.querySelector(".gm-hud-step").textContent =
        `${String(step).padStart(2, "0")} / ${String(total).padStart(2, "0")}`;
      hud.querySelector(".gm-hud-title").textContent = title || "";
      hud.querySelector(".gm-hud-subtitle").textContent = subtitle || "";
      hud.querySelector(".gm-hud-track i").style.width =
        `${Math.max(0, Math.min(100, (Number(step) / Number(total)) * 100))}%`;
    };

    window.__demoIntro = (title, subtitle, chips, visibleMs = 2800) => {
      hud.classList.remove("is-visible");
      cursor.classList.remove("is-visible", "is-down");
      click.classList.remove("is-active");
      intro.querySelector("h1").textContent = title;
      intro.querySelector(".gm-intro-lead").textContent = subtitle;
      if (Array.isArray(chips) && chips.length) {
        intro.querySelector(".gm-intro-chips").innerHTML = chips
          .map((chip, idx) => `${idx ? "<i>→</i>" : ""}<span>${String(chip)}</span>`)
          .join("");
      }
      intro.classList.add("is-visible");
      if (introTimer) clearTimeout(introTimer);
      introTimer = setTimeout(() => intro.classList.remove("is-visible"), Number(visibleMs));
    };

    const place = (element, x, y) => {
      element.style.left = `${x / ZOOM}px`;
      element.style.top = `${y / ZOOM}px`;
    };

    window.addEventListener("mousemove", event => {
      place(cursor, event.clientX, event.clientY);
      cursor.classList.add("is-visible");
    }, { passive: true });
    window.addEventListener("mousedown", event => {
      cursor.classList.add("is-down");
      place(click, event.clientX, event.clientY);
      click.classList.remove("is-active");
      void click.offsetWidth;
      click.classList.add("is-active");
    }, { passive: true });
    window.addEventListener("mouseup", () => cursor.classList.remove("is-down"), { passive: true });
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install, { once: true });
  } else {
    install();
  }
})();
"""


def wait_for_server(base_url: str, timeout_seconds: float = 45.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/healthz", timeout=4) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(0.5)
    raise RuntimeError(f"无法连接食安雷达服务：{base_url}；最后错误：{last_error}")


def get_health(base_url: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{base_url}/healthz", timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def ensure_preview_run(base_url: str) -> int | None:
    with urllib.request.urlopen(f"{base_url}/admin/runs", timeout=20) as response:
        html = response.read().decode("utf-8", errors="ignore")
    matches = re.findall(r"/admin/runs/(\d+)", html)
    if matches:
        return int(matches[0])

    health = get_health(base_url)
    if health.get("feishu", {}).get("configured"):
        return None
    request = urllib.request.Request(f"{base_url}/admin/push-now", data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=90) as response:
        final_url = response.geturl()
        response.read()
    match = re.search(r"/admin/runs/(\d+)", final_url)
    return int(match.group(1)) if match else None


def apply_app_zoom(page: Page) -> None:
    page.evaluate("(zoom) => { document.body.style.zoom = String(zoom); }", APP_ZOOM)
    page.wait_for_timeout(180)


def move_to(page: Page, locator: Any, steps: int = 18) -> None:
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if not box:
        return
    page.mouse.move(
        box["x"] + box["width"] / 2,
        box["y"] + box["height"] / 2,
        steps=steps,
    )
    page.wait_for_timeout(150)


def click_locator(page: Page, locator: Any) -> None:
    move_to(page, locator)
    box = locator.bounding_box()
    if not box:
        locator.click()
        return
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def click_and_wait(page: Page, locator: Any, timeout: int = 60000) -> None:
    with page.expect_navigation(wait_until="networkidle", timeout=timeout):
        click_locator(page, locator)


def goto_page(page: Page, base_url: str, path: str) -> None:
    page.goto(base_url + path, wait_until="networkidle", timeout=60000)
    apply_app_zoom(page)
    page.wait_for_timeout(300)


def capture_static_screenshots(browser: Any, base_url: str, run_id: int | None) -> list[str]:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport=VIEWPORT,
        screen=VIEWPORT,
        device_scale_factor=1,
        locale="zh-CN",
    )
    page = context.new_page()

    def shot(name: str) -> None:
        page.screenshot(path=str(SCREENSHOT_DIR / name), full_page=False)

    goto_page(page, base_url, "/")
    shot("01-dashboard.png")

    goto_page(page, base_url, "/admin/risks")
    shot("02-risk-panel.png")

    goto_page(page, base_url, "/admin/risks/1")
    shot("03-risk-detail.png")
    page.evaluate("document.querySelector('.chart-grid')?.scrollIntoView({block: 'center'})")
    page.wait_for_timeout(350)
    shot("04-risk-evidence.png")

    goto_page(page, base_url, "/admin/preview")
    shot("05-city-daily-preview.png")

    if run_id is not None:
        goto_page(page, base_url, f"/admin/runs/{run_id}")
        shot("06-run-preview.png")

    goto_page(page, base_url, "/admin/areas")
    shot("07-area-view.png")

    goto_page(page, base_url, "/admin/stores")
    shot("08-store-management.png")

    goto_page(page, base_url, "/admin/data?table=iot_readings")
    shot("09-mysql-data-browser.png")

    goto_page(page, base_url, "/admin/settings")
    shot("10-settings-feishu.png")
    page.evaluate(
        """() => {
          const panel = Array.from(document.querySelectorAll('.panel'))
            .find(item => item.innerText.includes('AI 分析服务'));
          panel?.scrollIntoView({block: 'center'});
        }"""
    )
    page.wait_for_timeout(350)
    shot("11-settings-agent-archive.png")

    goto_page(page, base_url, "/admin/recipients")
    shot("12-recipient-management.png")

    context.close()
    return sorted(path.name for path in SCREENSHOT_DIR.glob("*.png"))


def record_video(browser: Any, base_url: str, raw_dir: Path) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport=VIEWPORT,
        screen=VIEWPORT,
        device_scale_factor=1,
        locale="zh-CN",
        record_video_dir=str(raw_dir),
        record_video_size=VIEWPORT,
    )
    context.add_init_script(OVERLAY_SCRIPT)
    page = context.new_page()
    page.goto(base_url + "/", wait_until="networkidle", timeout=60000)
    video = page.video
    page.wait_for_timeout(120)

    page.evaluate(
        """() => window.__demoIntro(
          "门店食安风险雷达",
          "从 72,000 条 IoT 温度读数出发，用五级风险规则、Codex 分析 Agent 和飞书城市日报，把食安异常提前变成可处置的行动。",
          ["50 家模拟门店", "五维风险评分", "证据链详情", "城市日报预览"],
          2800
        )"""
    )
    page.wait_for_timeout(2950)

    page.evaluate(
        """() => window.__demoSetStep(
          1, 10,
          "仪表盘总览",
          "50 家模拟门店 · 72,000 条 IoT 温度读数 · 50 家门店完成五级风险扫描"
        )"""
    )
    move_to(page, page.locator(".stats-grid .stat-card").first)
    page.wait_for_timeout(900)
    page.evaluate("window.scrollTo({top: 610, behavior: 'smooth'})")
    page.wait_for_timeout(900)
    move_to(page, page.locator(".risk-grid, .panel").filter(has_text="风险门店 Top 5").first)
    page.wait_for_timeout(1700)
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    page.wait_for_timeout(700)

    click_and_wait(page, page.locator(".risk-card.risk-severe").first)
    page.wait_for_timeout(500)
    page.evaluate(
        """() => window.__demoSetStep(
          2, 10,
          "从风险等级钻取到门店",
          "风险面板支持按等级、日期、大区和城市联动筛选；严重风险 2 家"
        )"""
    )
    move_to(page, page.locator(".scope-btn, .btn").filter(has_text="严重风险").first)
    page.wait_for_timeout(1500)
    click_and_wait(page, page.locator("a", has_text="查看详情").first)
    page.wait_for_timeout(500)

    page.evaluate(
        """() => window.__demoSetStep(
          3, 10,
          "证据链与处置闭环",
          "风险结论、投诉、处理状态、区域经理与门店资料在同一页对齐"
        )"""
    )
    move_to(page, page.locator("section.panel").filter(has_text="处理情况").first)
    page.wait_for_timeout(1500)
    page.evaluate("document.querySelector('.chart-grid')?.scrollIntoView({block: 'center', behavior: 'smooth'})")
    page.wait_for_timeout(1000)
    page.evaluate(
        """() => window.__demoSetStep(
          3, 10,
          "传感器曲线与 AI / 规则建议",
          "每条异常都有可追溯的原始证据；AI 不可用时自动回退规则建议，不阻塞业务"
        )"""
    )
    move_to(page, page.locator(".chart-card").first)
    page.wait_for_timeout(2200)
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    page.wait_for_timeout(550)

    click_and_wait(page, page.locator(".nav a", has_text="区域视图").first)
    page.wait_for_timeout(500)
    page.evaluate(
        """() => window.__demoSetStep(
          4, 10,
          "四级区域视图",
          "按大区—省—市—区逐层筛选，按城市聚合展示全部门店与风险"
        )"""
    )
    move_to(page, page.locator(".scope-btn").filter(has_text="华东").first)
    page.wait_for_timeout(900)
    click_and_wait(page, page.locator(".scope-btn").filter(has_text="华东").first)
    page.wait_for_timeout(600)
    page.evaluate(
        """() => window.__demoSetStep(
          4, 10,
          "华东大区 · 35 家门店",
          "区域标签贯穿门店、风险、负责人匹配和推送卡片"
        )"""
    )
    page.wait_for_timeout(1600)

    click_and_wait(page, page.locator(".nav a", has_text="门店").first)
    page.wait_for_timeout(550)
    page.evaluate(
        """() => window.__demoSetStep(
          5, 10,
          "门店与区域负责人",
          "维护四级区域标签、区域经理、店长与飞书 Open ID，为精准推送建立组织底表"
        )"""
    )
    move_to(page, page.locator(".scope-group tbody tr").first)
    page.wait_for_timeout(1900)

    click_and_wait(page, page.locator(".nav a", has_text="MySQL 数据").first)
    page.wait_for_timeout(450)
    select = page.locator("select[name='table']")
    move_to(page, select)
    with page.expect_navigation(wait_until="networkidle", timeout=60000):
        select.select_option("iot_readings")
    page.wait_for_timeout(550)
    page.evaluate(
        """() => window.__demoSetStep(
          6, 10,
          "MySQL 原始数据直接可查",
          "在后台查看 72,000 条 IoT 温度读数、库存批次、点检、售后和风险评分"
        )"""
    )
    move_to(page, page.locator(".data-table tbody tr").first)
    page.wait_for_timeout(2100)

    click_and_wait(page, page.locator(".nav a", has_text="仪表盘").first)
    page.wait_for_timeout(550)
    page.evaluate(
        """() => window.__demoSetStep(
          7, 10,
          "触发昨日城市日报",
          "点击「立即推送昨日日报」；未配置飞书时自动进入本地预览，不伪造外部发送"
        )"""
    )
    move_to(page, page.locator("button", has_text="立即推送昨日日报").first)
    page.wait_for_timeout(900)
    click_and_wait(page, page.locator("button", has_text="立即推送昨日日报").first, timeout=120000)
    page.wait_for_timeout(500)
    page.evaluate(
        """() => window.__demoSetStep(
          8, 10,
          "运行留痕与本地预览结果",
          "本次生成 8 张城市日报卡片：成功 0，预览 8，失败 0；状态与卡片 JSON 完整留痕"
        )"""
    )
    page.wait_for_timeout(2200)

    click_and_wait(page, page.locator("a", has_text="预览当前卡片").first)
    page.wait_for_timeout(550)
    page.evaluate(
        """() => window.__demoSetStep(
          9, 10,
          "城市日报卡片预览",
          "按城市拆分门店、聚合投诉与处理闭环；未绑定 Open ID 时明确提示，不生成虚假 @ 提醒"
        )"""
    )
    move_to(page, page.locator(".panel").filter(has_text="华东-江苏-南京").first)
    page.wait_for_timeout(1000)
    page.locator("details summary").filter(has_text="飞书卡片 JSON").first.click()
    page.wait_for_timeout(900)
    page.evaluate(
        """() => window.__demoSetStep(
          9, 10,
          "飞书卡片 JSON 可直接核对",
          "每条城市卡片都保留收件人、区域、门店明细、AI 来源和错误信息，便于复核"
        )"""
    )
    page.wait_for_timeout(1600)

    click_and_wait(page, page.locator(".nav a", has_text="设置").first)
    page.wait_for_timeout(550)
    page.evaluate(
        """() => window.__demoSetStep(
          10, 10,
          "运营控制台",
          "每日推送、飞书机器人、实时告警与静默时段、聊天归档、Cloud Doc、AI 服务统一配置"
        )"""
    )
    page.evaluate(
        """() => {
          const panel = Array.from(document.querySelectorAll('.panel'))
            .find(item => item.innerText.includes('实时异常告警'));
          panel?.scrollIntoView({block: 'center'});
        }"""
    )
    page.wait_for_timeout(650)
    move_to(page, page.locator(".panel").filter(has_text="实时异常告警").first)
    page.wait_for_timeout(1800)

    page.evaluate(
        """() => window.__demoIntro(
          "全流程留痕",
          "从 IoT 原始读数，到五级风险评分，到证据链详情，再到城市日报与飞书卡片预览——每一步都有来源、有状态、有记录。",
          ["异常识别", "AI / 规则建议", "处置闭环", "城市日报", "聊天归档"],
          2600
        )"""
    )
    page.wait_for_timeout(2750)

    context.close()
    raw_path = Path(video.path())
    if not raw_path.is_file() or raw_path.stat().st_size == 0:
        raise RuntimeError("Playwright 未生成有效视频文件")
    return raw_path


def find_ffmpeg() -> str | None:
    candidates = [
        os.environ.get("FFMPEG_PATH", ""),
        shutil.which("ffmpeg") or "",
        "/tmp/imageio_ffmpeg_pkg/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v9.0.2",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def convert_video(raw_path: Path) -> tuple[Path, Path]:
    mp4_path = OUTPUT_DIR / f"{VIDEO_NAME}.mp4"
    webm_path = OUTPUT_DIR / f"{VIDEO_NAME}.webm"
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        shutil.copy2(raw_path, webm_path)
        print("提示：未找到 FFmpeg，仅保留 Playwright WebM 视频。", file=sys.stderr)
        return mp4_path if mp4_path.exists() else webm_path, webm_path

    webm_result = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw_path), "-c", "copy", str(webm_path)],
        capture_output=True,
        text=True,
    )
    if webm_result.returncode != 0:
        raise RuntimeError(f"WebM 转封装失败：{webm_result.stderr}")

    mp4_result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_path),
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "16",
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
    )
    if mp4_result.returncode != 0:
        raise RuntimeError(f"MP4 转码失败：{mp4_result.stderr}")
    return mp4_path, webm_path


def main() -> int:
    parser = argparse.ArgumentParser(description="录制食安雷达实操视频与高清截图")
    parser.add_argument("--base-url", default=os.environ.get("GUMING_DEMO_URL", DEFAULT_BASE_URL))
    parser.add_argument("--skip-video", action="store_true")
    parser.add_argument("--skip-screenshots", action="store_true")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    wait_for_server(args.base_url)
    run_id = ensure_preview_run(args.base_url)

    raw_video_path: Path | None = None
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
        )
        try:
            if not args.skip_screenshots:
                screenshots = capture_static_screenshots(browser, args.base_url, run_id)
                print(json.dumps({"screenshots": screenshots}, ensure_ascii=False))
            if not args.skip_video:
                raw_video_path = record_video(browser, args.base_url, OUTPUT_DIR / ".raw-video")
        finally:
            browser.close()

    result: dict[str, Any] = {"run_id": run_id}
    if raw_video_path is not None:
        mp4_path, webm_path = convert_video(raw_video_path)
        result["video_mp4"] = str(mp4_path)
        result["video_webm"] = str(webm_path)
        shutil.rmtree(raw_video_path.parent, ignore_errors=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
