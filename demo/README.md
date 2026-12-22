# 演示素材

本目录集中存放 README 使用的封面、视频、字幕和界面截图。

| 文件 / 目录 | 说明 |
|---|---|
| `project-cover.png` | 2560×1440 封面原图 |
| `project-cover-1280.jpg` | README 使用的 1280×720 轻量封面 |
| `guming-promo.mp4` | 80 秒宣传片，H.264 编码 |
| `guming-promo.ass`、`guming-promo.srt` | 宣传片中文字幕源文件 |
| `guming-full-demo.mp4` | 完整实操演示，H.264 编码 |
| `guming-full-demo.webm` | 完整实操演示的 WebM 版本 |
| `screenshots/` | 12 张 1920×1080 页面截图 |

素材由 `scripts/demo/` 下的脚本生成：

- `record_demo.py`：操作本地页面并录屏、截图。
- `render_cover.py`：根据页面截图合成项目封面。
- `render_promo.py`：剪辑宣传片并生成字幕；需要 `ffmpeg` 和通过 `REFERENCE_VIDEO_PATH` 指定的参考视频。

设置页截图来自历史录制环境，仅用于保留真实页面外观；当前仓库不包含外部服务凭据。
