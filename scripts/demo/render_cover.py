#!/usr/bin/env python3
"""Render the 2560x1440 promotional cover from real application screenshots."""

from __future__ import annotations

import base64
import html
import os
import shutil
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = PROJECT_ROOT / "demo"
SCREENSHOT_DIR = OUTPUT_DIR / "screenshots"
COVER_PNG = OUTPUT_DIR / "project-cover.png"
COVER_JPG = OUTPUT_DIR / "project-cover-1280.jpg"
VIEWPORT = {"width": 2560, "height": 1440}


def image_data_uri(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"缺少封面所需截图：{path}")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def build_html(main_shot: str, detail_shot: str, preview_shot: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; width: 2560px; height: 1440px; overflow: hidden; }}
  body {{
    position: relative;
    color: #f6fbfb;
    font-family: "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "PingFang SC", sans-serif;
    background:
      radial-gradient(circle at 14% 18%, rgba(45, 212, 191, .22), transparent 31%),
      radial-gradient(circle at 86% 76%, rgba(251, 191, 36, .15), transparent 29%),
      linear-gradient(135deg, #04111a 0%, #08212a 47%, #05131d 100%);
  }}
  .grid {{
    position: absolute; inset: 0;
    background-image:
      linear-gradient(rgba(148, 163, 184, .052) 1px, transparent 1px),
      linear-gradient(90deg, rgba(148, 163, 184, .052) 1px, transparent 1px);
    background-size: 64px 64px;
    mask-image: linear-gradient(120deg, rgba(0,0,0,.88), rgba(0,0,0,.28));
  }}
  .glow {{
    position: absolute; width: 860px; height: 860px; border-radius: 50%;
    filter: blur(80px); opacity: .22; pointer-events: none;
  }}
  .glow-a {{ left: -260px; top: -260px; background: #2dd4bf; }}
  .glow-b {{ right: -300px; bottom: -330px; background: #f59e0b; }}
  .beam {{
    position: absolute; left: 800px; top: -180px; width: 420px; height: 1900px;
    background: linear-gradient(180deg, rgba(94,234,212,.15), rgba(94,234,212,0));
    transform: rotate(24deg); filter: blur(18px); opacity: .55;
  }}

  .content {{ position: absolute; inset: 0; z-index: 4; }}
  .brand-row {{ position: absolute; left: 112px; top: 86px; display: flex; align-items: center; gap: 22px; }}
  .mark {{
    width: 84px; height: 84px; border-radius: 23px; display: grid; place-items: center;
    color: #052e16; font-size: 46px; font-weight: 900;
    background: linear-gradient(135deg, #5eead4, #38bdf8);
    box-shadow: 0 24px 60px rgba(45, 212, 191, .26);
  }}
  .brand-row .kicker {{ color: #7dd3fc; font-size: 18px; font-weight: 800; letter-spacing: .2em; }}
  .brand-row .kicker-sub {{ margin-top: 4px; color: rgba(186, 230, 253, .66); font-size: 15px; letter-spacing: .12em; }}
  .badge {{
    position: absolute; right: 88px; top: 92px; z-index: 9;
    padding: 18px 28px; border-radius: 999px;
    color: #fde68a; background: rgba(7, 25, 34, .82);
    border: 1px solid rgba(251, 191, 36, .34);
    font-size: 20px; font-weight: 800; letter-spacing: .08em;
    box-shadow: 0 20px 52px rgba(0,0,0,.3);
  }}

  h1 {{
    position: absolute; left: 104px; top: 292px; width: 1120px; margin: 0;
    font-size: 122px; line-height: 1.12; letter-spacing: -.055em; font-weight: 900;
    text-shadow: 0 24px 70px rgba(0,0,0,.34);
  }}
  h1 em {{ color: #5eead4; font-style: normal; }}
  .subtitle {{
    position: absolute; left: 112px; top: 600px; width: 1000px;
    color: rgba(226, 244, 248, .78); font-size: 29px; line-height: 1.7;
  }}
  .subtitle strong {{ color: #fde68a; font-weight: 800; }}
  .pills {{
    position: absolute; left: 112px; top: 760px; width: 980px;
    display: flex; flex-wrap: wrap; gap: 16px;
  }}
  .pill {{
    padding: 15px 23px; border-radius: 999px; font-size: 21px; font-weight: 750;
    color: #e7fffb; background: rgba(45, 212, 191, .11);
    border: 1px solid rgba(94, 234, 212, .28);
  }}
  .pill.hot {{ color: #fff4d6; background: rgba(251, 191, 36, .11); border-color: rgba(251, 191, 36, .34); }}
  .stats {{ position: absolute; left: 112px; top: 946px; display: flex; gap: 60px; }}
  .stat strong {{ display: block; font-size: 62px; line-height: 1; letter-spacing: -.04em; color: #fff; }}
  .stat strong em {{ font-style: normal; color: #5eead4; font-size: 31px; margin-left: 4px; }}
  .stat span {{ display: block; margin-top: 13px; color: rgba(193, 222, 230, .62); font-size: 18px; }}
  .flow {{
    position: absolute; left: 112px; top: 1198px; width: 1100px;
    padding: 20px 24px; border-radius: 18px;
    background: rgba(5, 19, 28, .66); border: 1px solid rgba(125, 211, 252, .16);
    color: rgba(222, 242, 247, .78); font-size: 18px; line-height: 1.55;
  }}
  .flow b {{ color: #5eead4; }}
  .footer {{
    position: absolute; left: 112px; bottom: 66px;
    color: rgba(179, 211, 221, .45); font-size: 17px; font-weight: 700; letter-spacing: .11em;
  }}

  .stack {{ position: absolute; inset: 0; z-index: 3; }}
  .window {{
    position: absolute; overflow: hidden; border-radius: 28px;
    background: #0a1f28;
    border: 2px solid rgba(94, 234, 212, .26);
    box-shadow: 0 50px 140px rgba(0, 0, 0, .56), 0 0 0 1px rgba(255,255,255,.04) inset;
  }}
  .window.main {{ left: 1140px; top: 170px; width: 1460px; transform: rotate(-1deg); }}
  .window.detail {{
    left: 1415px; top: 840px; width: 1100px; transform: rotate(1.4deg);
    border-color: rgba(251, 191, 36, .32);
  }}
  .window.preview {{
    left: 1660px; top: 560px; width: 650px; transform: rotate(-3.2deg);
    border-color: rgba(125, 211, 252, .32); opacity: .97;
  }}
  .chrome {{
    height: 54px; display: flex; align-items: center; justify-content: space-between;
    padding: 0 20px; background: linear-gradient(90deg, #0a202a, #12343c);
    border-bottom: 1px solid rgba(125, 211, 252, .14);
  }}
  .dots {{ display: flex; gap: 9px; }}
  .dots i {{ width: 11px; height: 11px; border-radius: 50%; background: #4d6b72; display: block; }}
  .dots i:first-child {{ background: #44d7b6; }}
  .dots i:nth-child(2) {{ background: #f3b65c; }}
  .chrome b {{ font-size: 16px; color: rgba(222, 245, 240, .72); letter-spacing: .04em; }}
  .window img {{ display: block; width: 100%; height: auto; }}
  .caption {{
    position: absolute; left: 112px; top: 1276px;
    display: none;
  }}

  .seal {{
    position: absolute; right: 88px; bottom: 74px; z-index: 10;
    display: flex; align-items: center; gap: 12px;
    padding: 15px 21px; border-radius: 14px;
    color: rgba(226, 250, 245, .82); font-size: 18px; font-weight: 700;
    background: rgba(4, 17, 25, .84); border: 1px solid rgba(94, 234, 212, .22);
    box-shadow: 0 18px 44px rgba(0,0,0,.3);
  }}
  .seal i {{ width: 10px; height: 10px; border-radius: 50%; background: #5eead4; box-shadow: 0 0 0 7px rgba(94,234,212,.12); }}
</style>
</head>
<body>
  <div class="grid"></div>
  <div class="glow glow-a"></div>
  <div class="glow glow-b"></div>
  <div class="beam"></div>
  <div class="badge">LOCAL AGENT DEMO · 1080P WALKTHROUGH</div>

  <main class="content">
    <div class="brand-row">
      <div class="mark">茶</div>
      <div>
        <div class="kicker">FOOD SAFETY RADAR</div>
        <div class="kicker-sub">门店食安风险监测与证据链 Agent</div>
      </div>
    </div>

    <h1>让每一家门店的<br><em>风险提前被看见</em></h1>
    <div class="subtitle">
      从 <strong>72,000 条 IoT 温度读数</strong> 出发，用五级风险规则、Codex 分析 Agent<br>
      与飞书城市日报，把食安异常提前变成可处置、可复核、可留痕的行动。
    </div>
    <div class="pills">
      <span class="pill">五维风险评分</span>
      <span class="pill">证据链详情</span>
      <span class="pill">实时异常告警</span>
      <span class="pill">城市日报卡片</span>
      <span class="pill hot">Chat Archive · Cloud Doc</span>
    </div>

    <div class="stats">
      <div class="stat"><strong>50<em> 家</em></strong><span>模拟门店</span></div>
      <div class="stat"><strong>72,000<em> 条</em></strong><span>IoT 温度读数</span></div>
      <div class="stat"><strong>5<em> 级</em></strong><span>风险评分模型</span></div>
      <div class="stat"><strong>8<em> 城</em></strong><span>城市日报卡片</span></div>
    </div>

    <div class="flow">
      <b>业务闭环：</b>IoT / 批次 / 点检 / 售后 → 规则评分 → Codex 分析或规则回退 → 城市日报 / 实时告警 → 聊天归档
    </div>
    <div class="footer">FLASK · MYSQL 8 · CODEX AGENT · FEISHU · PYGal SVG · LOCAL DEMO</div>
  </main>

  <section class="stack">
    <div class="window main">
      <div class="chrome"><div class="dots"><i></i><i></i><i></i></div><b>食安雷达 · 实时风险仪表盘</b><span></span></div>
      <img src="{main_shot}" alt="食安雷达仪表盘">
    </div>
    <div class="window preview">
      <div class="chrome"><div class="dots"><i></i><i></i><i></i></div><b>城市日报卡片预览</b><span></span></div>
      <img src="{preview_shot}" alt="城市日报卡片预览">
    </div>
    <div class="window detail">
      <div class="chrome"><div class="dots"><i></i><i></i><i></i></div><b>风险详情 · 证据链与处置闭环</b><span></span></div>
      <img src="{detail_shot}" alt="风险详情">
    </div>
  </section>

  <div class="seal"><i></i>异常识别 · AI 分析 · 处置建议 · 飞书推送 · 全流程留痕</div>
</body>
</html>"""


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


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    main_shot = image_data_uri(SCREENSHOT_DIR / "01-dashboard.png")
    detail_shot = image_data_uri(SCREENSHOT_DIR / "03-risk-detail.png")
    preview_shot = image_data_uri(SCREENSHOT_DIR / "05-city-daily-preview.png")
    html_doc = build_html(main_shot, detail_shot, preview_shot)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--font-render-hinting=none", "--force-color-profile=srgb"],
        )
        try:
            context = browser.new_context(
                viewport=VIEWPORT,
                screen=VIEWPORT,
                device_scale_factor=1,
                locale="zh-CN",
            )
            page = context.new_page()
            page.set_content(html_doc, wait_until="load")
            page.wait_for_timeout(650)
            page.screenshot(path=str(COVER_PNG))
            context.close()
        finally:
            browser.close()

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 FFmpeg，无法生成 1280x720 JPG 封面")
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(COVER_PNG),
            "-vf",
            "scale=1280:720:flags=lanczos",
            "-q:v",
            "2",
            str(COVER_JPG),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"封面 JPG 生成失败：{result.stderr}")

    print(COVER_PNG)
    print(COVER_JPG)


if __name__ == "__main__":
    main()
