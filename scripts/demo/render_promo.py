#!/usr/bin/env python3
"""Render an 80-second promotional film from the walkthrough and real Feishu recording."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = PROJECT_ROOT / "demo"
SCREENSHOT_DIR = OUTPUT_DIR / "screenshots"
DEMO_VIDEO = OUTPUT_DIR / "guming-full-demo.mp4"
COVER_IMAGE = OUTPUT_DIR / "project-cover.png"
FINAL_VIDEO = OUTPUT_DIR / "guming-promo.mp4"
FINAL_ASS = OUTPUT_DIR / "guming-promo.ass"
FINAL_SRT = OUTPUT_DIR / "guming-promo.srt"
WORK_DIR = Path("/tmp/guming-promo-build")

WIDTH = 1920
HEIGHT = 1080
FPS = 25
DURATION = 80.0
BPM = 96.0
BEAT = 60.0 / BPM
BAR = BEAT * 4.0
SAMPLE_RATE = 48000

FONT_PATH = Path("/tmp/chrome-libs/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")
FONT_DIR = "/tmp/chrome-libs/usr/share/fonts"

BRAND = "门店食安风险雷达"
BRAND_EN = "FOOD SAFETY RADAR"
MINT = (94, 234, 212)
SKY = (56, 189, 248)
AMBER = (251, 191, 36)

SCENES = [
    {
        "key": "dashboard",
        "tag": "01 / 实时风险总览",
        "duration": 10.0,
        "layout": "full",
        "overlay_tag": "50 家门店 · 72,000 条读数",
        "accent": MINT,
    },
    {
        "key": "evidence",
        "tag": "02 / 风险钻取与证据链",
        "duration": 10.0,
        "layout": "full",
        "overlay_tag": "五级评分 · 原始证据",
        "accent": AMBER,
    },
    {
        "key": "feishu_city",
        "tag": "03 / 飞书城市日报",
        "duration": 12.5,
        "layout": "split",
        "headline": "本地卡片预览",
        "subline": "按城市聚合门店、风险与处理闭环",
        "stats": [("8 张", "城市日报卡片"), ("72,000", "条 IoT 读数"), ("0", "发送失败")],
        "right_tag": "真实飞书 · 城市日报",
        "accent": SKY,
    },
    {
        "key": "data_org",
        "tag": "04 / 区域与数据底表",
        "duration": 10.0,
        "layout": "full",
        "overlay_tag": "区域视图 × MySQL 原始数据",
        "accent": MINT,
    },
    {
        "key": "run_trace",
        "tag": "05 / 运行留痕与卡片复核",
        "duration": 12.5,
        "layout": "split",
        "headline": "运行结果可复核",
        "subline": "卡片 JSON、门店明细与飞书消息全链路留痕",
        "stats": [("8 张", "城市卡片"), ("100%", "运行留痕"), ("0", "失败")],
        "right_tag": "真实飞书 · 重点门店报告",
        "accent": AMBER,
    },
    {
        "key": "ai_fallback",
        "tag": "06 / AI 分析与规则兜底",
        "duration": 10.0,
        "layout": "full",
        "overlay_tag": "AI 分析 · 规则回退",
        "accent": SKY,
    },
]

CAPTIONS = [
    (0.5, 4.6, "50 家门店、72,000 条 IoT 温度读数，风险正在被实时看见。"),
    (5.5, 9.6, "五级风险规则自动扫描，异常门店一屏定位。"),
    (9.9, 14.5, "严重、高、中、低风险分层呈现，优先处理最危险的门店。"),
    (15.5, 19.6, "从风险等级钻取到门店，每一次判定都有原始证据。"),
    (20.0, 24.5, "传感器曲线、库存批次、点检与售后记录，在同一页完成对齐。"),
    (25.5, 30.8, "昨日城市日报按城市自动生成，重点门店与处置建议清晰列出。"),
    (31.2, 37.0, "飞书群同步触达区域经理，真实消息链路完整留痕。"),
    (38.0, 42.2, "区域视图与门店底表联动，让责任人和推送范围准确匹配。"),
    (42.6, 47.1, "IoT 读数、批次、点检和售后记录全部沉淀在 MySQL，可回查、可复核。"),
    (48.0, 53.4, "每日运行自动生成城市卡片，成功、预览和失败状态逐条记录。"),
    (53.8, 59.6, "一键查看卡片 JSON 与门店明细，每一次推送都可复核、可追溯。"),
    (60.5, 64.7, "Codex 可用时生成深度分析；不可用时自动回退规则建议。"),
    (65.0, 69.6, "模型与飞书通道异常，不会阻塞风险识别和日报生成。"),
    (70.6, 75.5, "让每一家门店的风险提前被看见，让每一次处置都有据可查。"),
    (75.9, 79.4, "门店食安风险雷达 · 从 IoT 监测到飞书协同的完整闭环。"),
]


def find_ffmpeg() -> str:
    candidates = [
        os.environ.get("FFMPEG_PATH", ""),
        shutil.which("ffmpeg") or "",
        "/tmp/imageio_ffmpeg_pkg/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v9.0.2",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("未找到 ffmpeg，请设置 FFMPEG_PATH")


FFMPEG = find_ffmpeg()


def resolve_reference_video() -> Path:
    configured = os.environ.get("REFERENCE_VIDEO_PATH", "").strip()
    if configured and Path(configured).is_file():
        return Path(configured)
    raise FileNotFoundError("未找到参考视频，请通过 REFERENCE_VIDEO_PATH 指定视频路径")


REFERENCE_VIDEO = resolve_reference_video()


def run_ffmpeg(args: list[str]) -> None:
    command = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args]
    subprocess.run(command, check=True)


def font(size: int) -> ImageFont.FreeTypeFont:
    if not FONT_PATH.is_file():
        raise FileNotFoundError(f"缺少中文字体：{FONT_PATH}")
    return ImageFont.truetype(str(FONT_PATH), size)


def vertical_gradient(top: tuple[int, int, int], mid: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    t = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)
    upper = t <= 0.52
    upper_t = t[upper] / 0.52
    lower_t = (t[~upper] - 0.52) / 0.48
    top_arr = np.array(top, dtype=np.float32)
    mid_arr = np.array(mid, dtype=np.float32)
    bottom_arr = np.array(bottom, dtype=np.float32)
    rows = np.empty((HEIGHT, 3), dtype=np.float32)
    rows[upper] = top_arr + (mid_arr - top_arr) * upper_t[:, None]
    rows[~upper] = mid_arr + (bottom_arr - mid_arr) * lower_t[:, None]
    arr = np.repeat(rows[:, None, :], WIDTH, axis=1).astype(np.uint8)
    return Image.fromarray(arr, "RGB").convert("RGBA")


def add_glow(base: Image.Image, center: tuple[int, int], radius: int, color: tuple[int, int, int], alpha: int) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy = center
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(radius * 0.42))
    base.alpha_composite(layer)


def add_grid(base: Image.Image) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for x in range(0, WIDTH, 56):
        draw.line((x, 0, x, HEIGHT), fill=(148, 163, 184, 12), width=1)
    for y in range(0, HEIGHT, 56):
        draw.line((0, y, WIDTH, y), fill=(148, 163, 184, 12), width=1)
    base.alpha_composite(layer)


def add_bottom_shade(base: Image.Image) -> None:
    overlay = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
    start_y = 900
    ramp = np.linspace(0.0, 1.0, HEIGHT - start_y, dtype=np.float32)
    overlay[start_y:, :, 0:3] = (2, 8, 13)
    overlay[start_y:, :, 3] = (ramp[:, None] * 205).astype(np.uint8)
    base.alpha_composite(Image.fromarray(overlay, "RGBA"))
    draw = ImageDraw.Draw(base)
    draw.line((78, 1068, 1842, 1068), fill=(*MINT, 28), width=1)


def draw_brand(base: Image.Image) -> None:
    draw = ImageDraw.Draw(base)
    draw.rounded_rectangle((54, 14, 94, 54), radius=12, fill=(*MINT, 255))
    mark_font = font(23)
    mark_box = draw.textbbox((0, 0), "茶", font=mark_font)
    mark_w = mark_box[2] - mark_box[0]
    mark_h = mark_box[3] - mark_box[1]
    draw.text((74 - mark_w / 2, 34 - mark_h / 2 - mark_box[1]), "茶", font=mark_font, fill=(4, 32, 27, 255))
    draw.text((108, 13), BRAND, font=font(24), fill=(245, 252, 250, 255), stroke_width=1, stroke_fill=(245, 252, 250, 255))
    draw.text((109, 42), BRAND_EN, font=font(11), fill=(125, 211, 252, 215))


def draw_section_pill(base: Image.Image, text: str, accent: tuple[int, int, int]) -> None:
    draw = ImageDraw.Draw(base)
    pill_font = font(17)
    bbox = draw.textbbox((0, 0), text, font=pill_font)
    text_w = bbox[2] - bbox[0]
    pill_w = text_w + 52
    x2 = 1866
    x1 = x2 - pill_w
    y1, y2 = 18, 56
    draw.rounded_rectangle((x1, y1, x2, y2), radius=19, fill=(4, 19, 27, 218), outline=(*accent, 92), width=1)
    draw.ellipse((x1 + 15, 31, x1 + 25, 41), fill=(*accent, 255))
    text_h = bbox[3] - bbox[1]
    draw.text((x1 + 35, (y1 + y2 - text_h) / 2 - bbox[1]), text, font=pill_font, fill=(234, 253, 249, 255))


def draw_window_shadow(base: Image.Image, box: tuple[int, int, int, int], radius: int = 22) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle(box, radius=radius, fill=(0, 0, 0, 180))
    layer = layer.filter(ImageFilter.GaussianBlur(26))
    base.alpha_composite(layer)


def build_full_background(spec: dict[str, Any]) -> Image.Image:
    accent = spec["accent"]
    image = vertical_gradient((4, 15, 24), (8, 35, 43), (4, 15, 25))
    add_glow(image, (180, 160), 420, accent, 42)
    add_glow(image, (1740, 880), 460, AMBER, 20)
    add_grid(image)
    draw_brand(image)
    draw_section_pill(image, spec["tag"], accent)
    draw_window_shadow(image, (142, 50, 1778, 990))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((152, 60, 1768, 976), radius=16, fill=(3, 12, 18, 235), outline=(*accent, 55), width=1)
    add_bottom_shade(image)
    return image


def draw_stat_card(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], value: str, label: str, accent: tuple[int, int, int]) -> None:
    x1, y1, x2, y2 = box
    draw.rounded_rectangle(box, radius=18, fill=(9, 29, 37, 238), outline=(*accent, 52), width=1)
    draw.rounded_rectangle((x1 + 20, y1 + 18, x1 + 64, y1 + 23), radius=2, fill=(*accent, 230))
    value_font = font(43)
    label_font = font(20)
    draw.text((x1 + 20, y1 + 38), value, font=value_font, fill=(248, 253, 252, 255), stroke_width=1, stroke_fill=(248, 253, 252, 255))
    draw.text((x1 + 20, y1 + 104), label, font=label_font, fill=(188, 220, 227, 210))


def build_split_background(spec: dict[str, Any]) -> Image.Image:
    accent = spec["accent"]
    image = vertical_gradient((4, 15, 24), (7, 32, 41), (4, 15, 25))
    add_glow(image, (180, 200), 420, accent, 38)
    add_glow(image, (1730, 700), 460, AMBER, 18)
    add_grid(image)
    draw_brand(image)
    draw_section_pill(image, spec["tag"], accent)
    draw = ImageDraw.Draw(image)
    draw.text((160, 82), spec["headline"], font=font(42), fill=(247, 253, 251, 255), stroke_width=1, stroke_fill=(247, 253, 251, 255))
    draw.text((162, 140), spec["subline"], font=font(22), fill=(187, 219, 227, 210))
    draw_window_shadow(image, (148, 196, 1068, 726))
    draw.rounded_rectangle((152, 200, 1064, 720), radius=16, fill=(3, 12, 18, 238), outline=(*accent, 55), width=1)
    draw_window_shadow(image, (1128, 52, 1776, 984))
    draw.rounded_rectangle((1134, 60, 1766, 976), radius=16, fill=(3, 12, 18, 238), outline=(*accent, 55), width=1)
    arrow_color = (*accent, 210)
    draw.line((1084, 462, 1118, 462), fill=arrow_color, width=4)
    draw.polygon([(1118, 450), (1134, 462), (1118, 474)], fill=arrow_color)
    draw.text((1078, 420), "飞书", font=font(18), fill=(203, 236, 241, 210))
    stat_boxes = [
        (160, 754, 442, 924),
        (466, 754, 748, 924),
        (772, 754, 1054, 924),
    ]
    for box, (value, label) in zip(stat_boxes, spec["stats"]):
        draw_stat_card(draw, box, value, label, accent)
    add_bottom_shade(image)
    return image


def make_tag_pill(text: str, accent: tuple[int, int, int], path: Path) -> Path:
    pill_font = font(20)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = probe.textbbox((0, 0), text, font=pill_font, stroke_width=1)
    text_w = bbox[2] - bbox[0]
    visible_h = bbox[3] - bbox[1]
    height = 46
    width = text_w + 62
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=23, fill=(4, 18, 26, 232), outline=(*accent, 125), width=1)
    draw.ellipse((18, height // 2 - 5, 28, height // 2 + 5), fill=(*accent, 255))
    draw.text((40, (height - visible_h) / 2 - bbox[1]), text, font=pill_font, fill=(240, 255, 252, 255), stroke_width=1, stroke_fill=(240, 255, 252, 255))
    image.save(path)
    return path


def build_intro_card() -> Path:
    image = Image.open(COVER_IMAGE).convert("RGBA").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    overlay = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
    start_y = 900
    solid_y = 970
    overlay[start_y:, :, 0:3] = (2, 8, 13)
    overlay[start_y:solid_y, :, 3] = (np.linspace(0.0, 1.0, solid_y - start_y, dtype=np.float32)[:, None] * 255).astype(np.uint8)
    overlay[solid_y:, :, 3] = 255
    image.alpha_composite(Image.fromarray(overlay, "RGBA"))
    out = WORK_DIR / "intro-card.png"
    image.save(out)
    return out


def paste_window(base: Image.Image, screenshot: Path, box: tuple[int, int, int, int], rotate: float, chrome: int = 34) -> None:
    x, y, w, h = box
    shot = Image.open(screenshot).convert("RGBA").resize((w, h), Image.Resampling.LANCZOS)
    frame = Image.new("RGBA", (w, h + chrome), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((0, 0, w - 1, h + chrome - 1), radius=20, fill=(8, 25, 34, 255), outline=(*MINT, 79), width=2)
    draw.rounded_rectangle((0, 0, w - 1, chrome), radius=20, fill=(13, 39, 48, 255))
    draw.rectangle((0, chrome - 12, w - 1, chrome), fill=(13, 39, 48, 255))
    for idx, color in enumerate([(68, 215, 182), (243, 182, 92), (104, 135, 148)]):
        cx = 22 + idx * 18
        draw.ellipse((cx - 5, chrome // 2 - 5, cx + 5, chrome // 2 + 5), fill=(*color, 255))
    mask = Image.new("L", (w, h), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=14, fill=255)
    content = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    content.paste(shot, (0, 0), mask)
    frame.alpha_composite(content, (0, chrome))
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)
    shadow_draw.rounded_rectangle((x, y + 20, x + w, y + h + chrome + 20), radius=24, fill=(0, 0, 0, 165))
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    base.alpha_composite(shadow)
    rotated = frame.rotate(rotate, expand=True, resample=Image.Resampling.BICUBIC)
    base.alpha_composite(rotated, (x, y))


def build_outro_card() -> Path:
    image = vertical_gradient((4, 15, 24), (8, 36, 44), (4, 14, 23))
    add_glow(image, (160, 180), 480, MINT, 48)
    add_glow(image, (1760, 900), 500, AMBER, 28)
    add_grid(image)
    draw_brand(image)
    draw = ImageDraw.Draw(image)
    draw.text((94, 186), "让每一家门店的风险", font=font(86), fill=(248, 253, 252, 255), stroke_width=2, stroke_fill=(248, 253, 252, 255))
    draw.text((94, 302), "提前被看见", font=font(114), fill=(*MINT, 255), stroke_width=2, stroke_fill=(*MINT, 255))
    draw.text((100, 486), "从 IoT 监测、五级评分，到飞书城市日报与全流程留痕。", font=font(29), fill=(205, 230, 235, 225))
    metrics = [
        ("50", "家模拟门店"),
        ("72,000", "条 IoT 温度读数"),
        ("5", "级风险评分模型"),
        ("8", "城城市日报卡片"),
    ]
    for idx, (value, label) in enumerate(metrics):
        x = 98 + idx * 280
        draw.text((x, 610), value, font=font(56), fill=(249, 254, 253, 255), stroke_width=1, stroke_fill=(249, 254, 253, 255))
        draw.text((x + 2, 686), label, font=font(19), fill=(180, 215, 224, 195))
    draw.rounded_rectangle((96, 760, 1110, 842), radius=22, fill=(7, 31, 38, 225), outline=(*MINT, 64), width=1)
    draw.text((128, 783), "IoT 监测   ·   风险评分   ·   证据链   ·   飞书日报   ·   全流程留痕", font=font(24), fill=(226, 252, 247, 235))
    draw.text((100, 880), "完整实操视频 · PRD · README · 个人主页项目介绍", font=font(20), fill=(155, 198, 209, 190))
    paste_window(image, SCREENSHOT_DIR / "01-dashboard.png", (1070, 150, 760, 428), -1.4)
    paste_window(image, SCREENSHOT_DIR / "03-risk-detail.png", (1238, 620, 480, 270), 1.8)
    out = WORK_DIR / "outro-card.png"
    image.save(out)
    return out


def write_ass() -> None:
    lines = [
        "[Script Info]",
        "Title: 门店食安风险雷达宣传片",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Caption,WenQuanYi Zen Hei,44,&H00FFFFFF,&H000000FF,&H00101920,&H80000000,-1,0,0,0,100,100,0.5,0,1,4,2,2,90,90,58,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for start, end, text in CAPTIONS:
        lines.append(
            f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Caption,,0,0,0,,{{\\fad(220,220)}}{text}"
        )
    FINAL_ASS.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_srt() -> None:
    blocks = []
    for idx, (start, end, text) in enumerate(CAPTIONS, start=1):
        blocks.append(f"{idx}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n")
    FINAL_SRT.write_text("\n".join(blocks), encoding="utf-8")


def ass_time(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def srt_time(seconds: float) -> str:
    milliseconds = int(round(seconds * 1000))
    hours, rem = divmod(milliseconds, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def note_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def pan_gains(pan: float) -> tuple[float, float]:
    theta = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
    return math.cos(theta) * math.sqrt(2.0), math.sin(theta) * math.sqrt(2.0)


def add_signal(stem: np.ndarray, signal: np.ndarray, start_seconds: float, gain: float = 1.0, pan: float = 0.0) -> None:
    start = int(round(start_seconds * SAMPLE_RATE))
    if start >= len(stem) or start < 0:
        return
    end = min(len(stem), start + len(signal))
    segment = signal[: end - start]
    left, right = pan_gains(pan)
    stem[start:end, 0] += segment * gain * left
    stem[start:end, 1] += segment * gain * right


def adsr_envelope(length: int, attack: float, decay: float, sustain: float, release: float) -> np.ndarray:
    env = np.full(length, sustain, dtype=np.float32)
    attack_n = min(length, max(1, int(attack * SAMPLE_RATE)))
    env[:attack_n] = np.linspace(0.0, 1.0, attack_n, endpoint=False, dtype=np.float32)
    decay_n = min(length - attack_n, max(0, int(decay * SAMPLE_RATE)))
    if decay_n > 0:
        env[attack_n : attack_n + decay_n] = np.linspace(1.0, sustain, decay_n, endpoint=False, dtype=np.float32)
    release_n = min(length, max(1, int(release * SAMPLE_RATE)))
    env[-release_n:] *= np.linspace(1.0, 0.0, release_n, dtype=np.float32)
    return env


def pad_tone(freq: float, duration: float) -> np.ndarray:
    n = int(duration * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    wave = np.zeros(n, dtype=np.float32)
    for harmonic in range(1, 6):
        wave += np.sin(2.0 * math.pi * freq * harmonic * t + harmonic * 0.43) / (harmonic ** 1.55)
    return wave * adsr_envelope(n, 0.34, 0.38, 0.78, 0.62)


def pluck_tone(freq: float, duration: float = 0.25) -> np.ndarray:
    n = int(duration * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    wave = np.sin(2.0 * math.pi * freq * t) + 0.24 * np.sin(4.0 * math.pi * freq * t) + 0.07 * np.sin(6.0 * math.pi * freq * t)
    env = (1.0 - np.exp(-t / 0.004)) * np.exp(-t / 0.07)
    return wave * env


def bass_tone(freq: float, duration: float) -> np.ndarray:
    n = int(duration * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    wave = np.sin(2.0 * math.pi * freq * t) + 0.22 * np.sin(4.0 * math.pi * freq * t)
    env = adsr_envelope(n, 0.008, 0.05, 0.74, 0.05)
    return np.tanh(wave * 1.25) * env


def kick_tone() -> np.ndarray:
    n = int(0.38 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    freq = 45.0 + 105.0 * np.exp(-t / 0.032)
    phase = 2.0 * math.pi * np.cumsum(freq) / SAMPLE_RATE
    body = np.sin(phase) * np.exp(-t / 0.12)
    click = np.sin(2.0 * math.pi * 1100.0 * t) * np.exp(-t / 0.004) * 0.18
    return (body + click) * (1.0 - np.exp(-t / 0.002))


def filtered_noise(length: int, low: float, high: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(length).astype(np.float32)
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(length, 1.0 / SAMPLE_RATE)
    spectrum[(freqs < low) | (freqs > high)] = 0.0
    result = np.fft.irfft(spectrum, length).astype(np.float32)
    peak = float(np.max(np.abs(result))) or 1.0
    return result / peak


def clap_sample(seed: int) -> np.ndarray:
    n = int(0.26 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    noise = filtered_noise(n, 750.0, 6200.0, seed)
    env = 0.60 * np.exp(-t / 0.028) + 0.40 * np.exp(-t / 0.095)
    for offset in (0.0, 0.018, 0.036):
        idx = int(offset * SAMPLE_RATE)
        env[idx:] += 0.28 * np.exp(-t[: n - idx] / 0.012)
    return noise * np.minimum(env, 1.5) * 0.52


def hat_sample(open_hat: bool = False, seed: int = 51) -> np.ndarray:
    duration = 0.09 if open_hat else 0.055
    n = int(duration * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    noise = filtered_noise(n, 6200.0, 13500.0, seed)
    return noise * np.exp(-t / (0.032 if open_hat else 0.014)) * 0.34


def sweep_sample(duration: float) -> np.ndarray:
    n = int(duration * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    noise = filtered_noise(n, 650.0, 9000.0, 71)
    envelope = (t / duration) ** 2.3
    chirp_freq = 220.0 + 1350.0 * (t / duration) ** 1.6
    chirp = np.sin(2.0 * math.pi * np.cumsum(chirp_freq) / SAMPLE_RATE) * 0.18
    return (noise + chirp) * envelope * 0.36


def impact_sample() -> np.ndarray:
    n = int(0.75 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    sub = np.sin(2.0 * math.pi * 54.0 * t) * np.exp(-t / 0.24)
    air = filtered_noise(n, 80.0, 1800.0, 43) * np.exp(-t / 0.10) * 0.35
    return (sub + air) * (1.0 - np.exp(-t / 0.004)) * 0.48


def write_wav(path: Path, audio: np.ndarray) -> None:
    clipped = np.clip(audio, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm.tobytes())


def generate_bgm() -> Path:
    audio_dir = WORK_DIR / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    total_samples = int(DURATION * SAMPLE_RATE)
    pad = np.zeros((total_samples, 2), dtype=np.float32)
    drums = np.zeros((total_samples, 2), dtype=np.float32)
    bass = np.zeros((total_samples, 2), dtype=np.float32)
    pluck = np.zeros((total_samples, 2), dtype=np.float32)
    sfx = np.zeros((total_samples, 2), dtype=np.float32)

    chords = [
        [53, 57, 60, 64],
        [48, 55, 62, 64],
        [50, 53, 57, 60, 64],
        [46, 53, 57, 62],
    ]
    roots = [41, 36, 38, 34]
    arp_pattern = [0, 2, 1, 3, 2, 1, 3, 2]
    lead_pattern = [(0.0, 0, 0.78), (1.0, 2, 0.42), (1.5, 1, 0.58), (2.5, 2, 0.92)]

    for bar in range(32):
        chord = chords[bar % 4]
        bar_start = bar * BAR
        pad_gain = 0.040 if 2 <= bar < 28 else 0.050
        for idx, midi in enumerate(chord):
            hz = note_to_hz(midi)
            pan = (-0.38, 0.38, -0.18, 0.18, 0.0)[idx % 5]
            add_signal(pad, pad_tone(hz * 0.9984, BAR + 0.46), bar_start, pad_gain, pan)
            add_signal(pad, pad_tone(hz * 1.0016, BAR + 0.46), bar_start, pad_gain, -pan)

        if bar < 2 or bar >= 28:
            for step in range(8):
                midi = chord[(arp_pattern[step] + bar) % len(chord)] + 24
                gain = 0.036 if bar < 2 else max(0.020, 0.040 - (bar - 28) * 0.006)
                add_signal(pluck, pluck_tone(note_to_hz(midi)), bar_start + step * BEAT / 2.0, gain, -0.32 if step % 2 == 0 else 0.32)
            continue

        for step in range(8):
            midi = chord[(arp_pattern[step] + bar) % len(chord)] + 24
            position = bar_start + step * BEAT / 2.0
            gain = 0.048 if not (15 <= bar < 19) else 0.038
            add_signal(pluck, pluck_tone(note_to_hz(midi)), position, gain, -0.34 if step % 2 == 0 else 0.34)

        full_section = not (15 <= bar < 19)
        kick_gain = 0.44 if full_section else 0.28
        kick_positions = [0.0, 1.0, 2.0, 3.0] if full_section else [0.0, 2.0]
        for beat_pos in kick_positions:
            add_signal(drums, kick_tone(), bar_start + beat_pos * BEAT, kick_gain, 0.0)

        if full_section and bar >= 6:
            for beat_pos in (1.0, 3.0):
                add_signal(drums, clap_sample(101 + bar), bar_start + beat_pos * BEAT, 0.32, 0.0)

        hat_steps = range(8) if full_section else range(0, 8, 2)
        for step in hat_steps:
            position = bar_start + step * BEAT / 2.0
            gain = 0.16 if step % 2 == 0 else 0.105
            add_signal(drums, hat_sample(False, 31 + step), position, gain, 0.25 if step % 2 else -0.18)
            if full_section and bar >= 10:
                add_signal(drums, hat_sample(False, 61 + step), position + BEAT / 4.0, 0.055, 0.15)

        root = roots[bar % 4]
        if full_section:
            bass_pattern = [(0.0, 0, 0.30), (0.75, 0, 0.22), (1.5, 12, 0.24), (2.0, 0, 0.30), (2.75, 7, 0.22), (3.5, 0, 0.24)]
        else:
            bass_pattern = [(0.0, 0, 0.92), (2.0, 0, 0.92)]
        for beat_pos, interval, note_duration in bass_pattern:
            add_signal(bass, bass_tone(note_to_hz(root + interval), note_duration), bar_start + beat_pos * BEAT, 0.34, 0.0)

        if (10 <= bar < 15) or (19 <= bar < 28):
            for beat_pos, chord_idx, note_duration in lead_pattern:
                midi = chord[chord_idx % len(chord)] + 24
                add_signal(pluck, pluck_tone(note_to_hz(midi), note_duration), bar_start + beat_pos * BEAT, 0.060, 0.0)

    for bar in range(28, 32):
        root = roots[bar % 4]
        if bar < 30:
            add_signal(bass, bass_tone(note_to_hz(root), BAR * 0.92), bar * BAR, 0.17, 0.0)
        else:
            add_signal(bass, bass_tone(note_to_hz(41), BAR * 0.94), bar * BAR, 0.17, 0.0)

    time_axis = np.arange(total_samples, dtype=np.float32) / SAMPLE_RATE
    bar_index = time_axis / BAR
    beat_phase = (time_axis % BEAT) / 0.13
    sidechain_mask = ((bar_index >= 2.0) & (bar_index < 28.0)).astype(np.float32)
    duck = 1.0 - 0.16 * np.exp(-beat_phase) * sidechain_mask
    pad *= duck[:, None]

    boundaries = [5.0, 15.0, 25.0, 37.5, 47.5, 60.0, 70.0]
    impacts = [5.0, 15.0, 25.0, 47.5, 60.0, 70.0]
    for boundary in boundaries:
        add_signal(sfx, sweep_sample(1.25), boundary - 1.25, 0.42, 0.0)
    for boundary in impacts:
        add_signal(sfx, impact_sample(), boundary, 0.42, 0.0)

    pad_path = audio_dir / "pad.wav"
    drums_path = audio_dir / "drums.wav"
    bass_path = audio_dir / "bass.wav"
    pluck_path = audio_dir / "pluck.wav"
    sfx_path = audio_dir / "sfx.wav"
    write_wav(pad_path, pad)
    write_wav(drums_path, drums)
    write_wav(bass_path, bass)
    write_wav(pluck_path, pluck)
    write_wav(sfx_path, sfx)

    mixed = audio_dir / "bgm.wav"
    filter_complex = (
        "[0:a]aecho=0.8:0.82:78|156:0.18|0.10,volume=0.74[pad];"
        "[1:a]volume=0.86[drums];"
        "[2:a]highpass=f=32,volume=0.90[bass];"
        "[3:a]aecho=0.8:0.84:110|220:0.22|0.12,volume=0.62[pluck];"
        "[4:a]volume=0.70[sfx];"
        "[pad][drums][bass][pluck][sfx]amix=inputs=5:normalize=0,alimiter=limit=0.94,"
        "loudnorm=I=-14:TP=-1.5:LRA=9,afade=t=in:st=0:d=0.8,afade=t=out:st=78.5:d=1.5[a]"
    )
    run_ffmpeg(
        [
            "-i",
            str(pad_path),
            "-i",
            str(drums_path),
            "-i",
            str(bass_path),
            "-i",
            str(pluck_path),
            "-i",
            str(sfx_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[a]",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(mixed),
        ]
    )
    return mixed


def clip_filter(source: str, required_duration: float, speed: float = 1.0) -> str:
    crop = "crop=1706:960:107:0" if source == "generated" else "crop=2420:1361:62:110"
    speed_filter = f"setpts=PTS/{speed:.4f}," if abs(speed - 1.0) > 1e-4 else ""
    return (
        f"{crop},scale=1600:900:flags=lanczos,fps={FPS},settb=AVTB,"
        f"{speed_filter}setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={required_duration:.3f},"
        f"trim=duration={required_duration:.3f},setpts=PTS-STARTPTS,unsharp=5:5:0.30:3:3:0.0"
    )


def render_full_scene(spec: dict[str, Any], source: str, start: float, duration: float, speed: float = 1.0) -> Path:
    scene_duration = float(spec["duration"])
    background = WORK_DIR / f"bg-{spec['key']}.png"
    build_full_background(spec).save(background)
    video_path = DEMO_VIDEO if source == "generated" else REFERENCE_VIDEO
    output = WORK_DIR / "scenes" / f"{spec['key']}.mp4"
    vf = clip_filter(source, scene_duration, speed)
    filter_complex = (
        "[0:v]format=yuv420p[bg];"
        f"[1:v]{vf}[v];"
        "[bg][v]overlay=160:68:shortest=1,"
        "drawbox=x=158:y=66:w=1604:h=904:color=0x5eead4@0.28:t=2,format=yuv420p[out]"
    )
    run_ffmpeg(
        [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-t",
            f"{scene_duration:.3f}",
            "-i",
            str(background),
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(video_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-t",
            f"{scene_duration:.3f}",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(output),
        ]
    )
    return output


def render_crossfade_scene(spec: dict[str, Any]) -> Path:
    scene_duration = float(spec["duration"])
    background = WORK_DIR / f"bg-{spec['key']}.png"
    build_full_background(spec).save(background)
    output = WORK_DIR / "scenes" / f"{spec['key']}.mp4"
    ref_filter = clip_filter("reference", 5.6)
    gen_filter = clip_filter("generated", 5.6, speed=0.8929)
    filter_complex = (
        "[0:v]format=yuv420p[bg];"
        f"[1:v]{ref_filter}[ref];"
        f"[2:v]{gen_filter}[gen];"
        "[ref][gen]xfade=transition=fade:duration=0.6:offset=4.4,setpts=PTS-STARTPTS[v];"
        "[bg][v]overlay=160:68:shortest=1,"
        "drawbox=x=158:y=66:w=1604:h=904:color=0x5eead4@0.28:t=2,format=yuv420p[out]"
    )
    run_ffmpeg(
        [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-t",
            f"{scene_duration:.3f}",
            "-i",
            str(background),
            "-ss",
            "120.0",
            "-t",
            "5.6",
            "-i",
            str(REFERENCE_VIDEO),
            "-ss",
            "40.0",
            "-t",
            "5.0",
            "-i",
            str(DEMO_VIDEO),
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-t",
            f"{scene_duration:.3f}",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(output),
        ]
    )
    return output


def split_left_filter(source: str, duration: float, speed: float = 1.0) -> str:
    crop = "crop=1706:960:107:0" if source == "generated" else "crop=2544:1431:0:0"
    speed_filter = f"setpts=PTS/{speed:.4f}," if abs(speed - 1.0) > 1e-4 else ""
    return (
        f"{crop},scale=900:506:flags=lanczos,fps={FPS},settb=AVTB,"
        f"{speed_filter}setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={duration:.3f},"
        f"trim=duration={duration:.3f},setpts=PTS-STARTPTS,unsharp=5:5:0.30:3:3:0.0"
    )


def render_split_scene(spec: dict[str, Any], left_mode: str) -> Path:
    scene_duration = float(spec["duration"])
    background = WORK_DIR / f"bg-{spec['key']}.png"
    build_split_background(spec).save(background)
    right_tag = make_tag_pill(spec["right_tag"], spec["accent"], WORK_DIR / f"tag-{spec['key']}-right.png")
    output = WORK_DIR / "scenes" / f"{spec['key']}.mp4"

    if left_mode == "preview":
        left_inputs = [
            ["-ss", "55.0", "-t", "10.6", "-i", str(DEMO_VIDEO)],
        ]
        left_filter = split_left_filter("generated", scene_duration, 0.85)
        left_graph = f"[1:v]{left_filter}[left];"
        tag_index = 2
    else:
        left_inputs = [
            ["-ss", "47.5", "-t", "6.0", "-i", str(DEMO_VIDEO)],
            ["-ss", "56.0", "-t", "7.0", "-i", str(DEMO_VIDEO)],
        ]
        first_filter = split_left_filter("generated", 6.0)
        second_filter = split_left_filter("generated", 7.0)
        left_graph = (
            f"[1:v]{first_filter}[l1];"
            f"[2:v]{second_filter}[l2];"
            "[l1][l2]xfade=transition=fade:duration=0.5:offset=5.5,setpts=PTS-STARTPTS[left];"
        )
        tag_index = 3

    right_start = 20.0 if left_mode == "preview" else 218.5
    right_filter = (
        "crop=1018:1476:756:0,scale=620:900:flags=lanczos,fps=25,settb=AVTB,setpts=PTS-STARTPTS,"
        f"tpad=stop_mode=clone:stop_duration={scene_duration:.3f},trim=duration={scene_duration:.3f},"
        "setpts=PTS-STARTPTS"
    )
    tag_x = 1440
    filter_complex = (
        "[0:v]format=yuv420p[bg];"
        f"{left_graph}"
        f"[{tag_index}:v]{right_filter}[right];"
        "[bg][left]overlay=160:206:shortest=1[base1];"
        "[base1][right]overlay=1140:68:shortest=1[base2];"
        f"[{tag_index + 1}:v]format=rgba[tag];"
        "[base2][tag]overlay="
        f"{tag_x}:84:shortest=1,"
        "drawbox=x=158:y=204:w=904:h=510:color=0x5eead4@0.28:t=2,"
        "drawbox=x=1138:y=66:w=624:h=904:color=0x5eead4@0.28:t=2,format=yuv420p[out]"
    )
    command = [
        "-loop",
        "1",
        "-framerate",
        str(FPS),
        "-t",
        f"{scene_duration:.3f}",
        "-i",
        str(background),
    ]
    for item in left_inputs:
        command.extend(item)
    command.extend(
        [
            "-ss",
            f"{right_start:.3f}",
            "-t",
            f"{scene_duration:.3f}",
            "-i",
            str(REFERENCE_VIDEO),
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-t",
            f"{scene_duration:.3f}",
            "-i",
            str(right_tag),
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-t",
            f"{scene_duration:.3f}",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(output),
        ]
    )
    run_ffmpeg(command)
    return output


def render_still_scene(image_path: Path, duration: float, frames: int, output_name: str, zoom_rate: float, fade_in: float, fade_out: float) -> Path:
    output = WORK_DIR / "scenes" / output_name
    fade_filters = f"fade=t=in:st=0:d={fade_in:.2f}"
    if fade_out > 0:
        fade_filters += f",fade=t=out:st={duration - fade_out:.2f}:d={fade_out:.2f}"
    vf = (
        f"zoompan=z='min(zoom+{zoom_rate:.5f},1.045)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p,{fade_filters}"
    )
    run_ffmpeg(
        [
            "-i",
            str(image_path),
            "-vf",
            vf,
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(output),
        ]
    )
    return output


def concat_scenes(scene_paths: list[Path]) -> Path:
    concat_file = WORK_DIR / "scenes.txt"
    concat_file.write_text("".join(f"file '{path}'\n" for path in scene_paths), encoding="utf-8")
    merged = WORK_DIR / "video-no-captions.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", str(merged)])
    return merged


def mux_final(video_path: Path, bgm_path: Path) -> Path:
    ass_filter = f"ass=filename='{FINAL_ASS}':fontsdir='{FONT_DIR}'"
    run_ffmpeg(
        [
            "-i",
            str(video_path),
            "-i",
            str(bgm_path),
            "-filter_complex",
            f"[0:v]{ass_filter}[v]",
            "-map",
            "[v]",
            "-map",
            "1:a:0",
            "-t",
            f"{DURATION:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            str(FINAL_VIDEO),
        ]
    )
    return FINAL_VIDEO


def main() -> int:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    (WORK_DIR / "scenes").mkdir(parents=True, exist_ok=True)
    for required in (DEMO_VIDEO, REFERENCE_VIDEO, COVER_IMAGE, SCREENSHOT_DIR / "01-dashboard.png", SCREENSHOT_DIR / "03-risk-detail.png"):
        if not required.is_file():
            raise FileNotFoundError(f"缺少素材：{required}")

    write_ass()
    write_srt()
    bgm_path = generate_bgm()

    intro_image = build_intro_card()
    outro_image = build_outro_card()
    intro_path = render_still_scene(intro_image, 5.0, 125, "intro.mp4", 0.00032, 0.5, 0.0)
    outro_path = render_still_scene(outro_image, 10.0, 250, "outro.mp4", 0.00016, 0.0, 0.6)

    scene_paths = [intro_path]
    scene_paths.append(render_full_scene(SCENES[0], "generated", 3.6, 10.0))
    scene_paths.append(render_full_scene(SCENES[1], "generated", 14.0, 10.0))
    scene_paths.append(render_split_scene(SCENES[2], "preview"))
    scene_paths.append(render_crossfade_scene(SCENES[3]))
    scene_paths.append(render_split_scene(SCENES[4], "run"))
    scene_paths.append(render_full_scene(SCENES[5], "reference", 9.0, 10.0))
    scene_paths.append(outro_path)

    merged = concat_scenes(scene_paths)
    final = mux_final(merged, bgm_path)
    print(final)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
