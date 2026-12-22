<div align="center">

# 门店食安风险雷达 Agent

**从过程数据提前看见风险，让每条结论都有证据。**

面向连锁门店的食安风险监测与证据链应用：汇总 IoT 温度、库存效期、门店点检、售后投诉与处理记录，由确定性规则识别风险并生成处置建议，在本地完成城市日报与告警预览。本仓库是本地 Demo，不包含飞书应用凭据、Webhook 或 LLM/Codex 配置。

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-Web%20App-000000?logo=flask&logoColor=white)
![MySQL 8.x](https://img.shields.io/badge/MySQL-8.x-4479A1?logo=mysql&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker%20Compose-Ready-2496ED?logo=docker&logoColor=white)
![模拟数据](https://img.shields.io/badge/Data-Simulated-F59E0B)

[![项目封面：门店食安风险雷达 Agent](demo/project-cover-1280.jpg)](demo/guming-promo.mp4)

**点击封面观看 80 秒宣传片**

[快速开始](#快速开始) · [核心能力](#核心能力) · [系统架构](#系统架构) · [界面预览](#界面预览) · [风险规则](#风险规则)

## 目录

- [项目亮点](#项目亮点)
- [宣传片与实操演示](#宣传片与实操演示)
- [快速开始](#快速开始)
- [核心能力](#核心能力)
- [系统架构](#系统架构)
- [界面预览](#界面预览)
- [风险规则](#风险规则)
- [配置说明](#配置说明)
- [目录结构](#目录结构)
- [测试](#测试)

## 项目亮点

- **从过程数据提前发现风险**：50 家模拟门店、72,000 条 IoT 温度读数，结合批次效期、点检缺失和售后投诉形成五级风险评分。
- **每条结论都能回到证据**：风险详情可追溯至温度曲线、异常明细、投诉记录、处理状态和复核时间，并支持展开原始证据 JSON。
- **本地优先，不依赖外部账号**：默认使用可解释的规则建议，外部分析与推送不参与本地演示，也不需要填写任何 API Key。
- **城市日报可预览、可留痕**：按城市拆分门店卡片，聚合投诉与处理闭环，在本地预览并记录卡片 JSON。
- **覆盖完整运营后台**：包含仪表盘、风险面板、风险详情、区域视图、门店与负责人管理、MySQL 数据浏览、运行记录和设置。
- **保留清晰的集成边界**：提供告警闭环证据 API，并将外部写动作隔离在工具策略中，便于后续按需扩展。

## 宣传片与实操演示

| 内容 | 格式 | 说明 |
|---|---|---|
| [80 秒宣传片](demo/guming-promo.mp4) | MP4 | 产品实操走查，结合真实群聊与后台录屏剪辑 |

## 快速开始

以下步骤默认从仓库根目录开始，需要安装 Docker 与 Docker Compose v2。

### 使用 Docker 启动

根目录的 Compose 配置只启动食安雷达与 MySQL，适合本地 Demo，不需要飞书、模型或其他外部服务账号。

在 Linux / macOS 中：

```bash
cp .env.example .env
```

在 Windows PowerShell 中：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，至少修改 `MYSQL_ROOT_PASSWORD`、`DB_PASSWORD` 和 `APP_SECRET_KEY`。配置模板只包含数据库、Flask 和模拟采集参数。

```bash
docker compose up --build -d
docker compose logs -f app
```

启动完成后可访问：

| 服务 | 地址 / 端口 |
|---|---|
| 运营后台 | <http://localhost:8088> |
| 健康检查 | <http://localhost:8088/healthz> |
| MySQL | `127.0.0.1:3307` |

首次启动会自动建表、生成模拟数据并计算风险评分。如需重建模拟数据，可在后台点击“重建门店数据”，或执行：

```bash
docker compose exec app python -c "from app.seed import force_seed; print(force_seed())"
```

停止服务：

```bash
docker compose down
```

### 使用本地 Python 开发

需要 Python 3.11+ 与 MySQL 8.x，不需要安装 Codex CLI 或配置模型。在仓库根目录按所用 Shell 创建虚拟环境。

Linux / macOS：

```bash
python3 -m venv .venv
. .venv/bin/activate
```

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

安装依赖并按实际环境设置数据库连接后启动：

```bash
pip install -r requirements.txt
python -m app.main
```

需要配置的数据库环境变量包括 `DB_HOST`、`DB_PORT`、`DB_USER`、`DB_PASSWORD` 和 `DB_NAME`。

## 核心能力

| 模块 | 能力 |
|---|---|
| 数据采集 | 50 家模拟门店、10 个四级区域、5 分钟粒度的 IoT 读数，以及批次、点检、售后与处理记录；时间窗可配置 |
| 风险规则 | 温控 30%、效期 25%、投诉 20%、点检 15%、数据质量 10%，输出 0–100 分和五级风险 |
| 分析建议 | 本地 Demo 默认使用可解释的规则建议，不调用外部模型；日报、告警和风险详情均可离线预览 |
| 城市日报 | 按城市拆分卡片，聚合投诉与处理闭环，保留卡片 JSON 供核对 |
| 实时告警 | 扫描当天异常，按等级阈值触发，支持去重、静默时段暂存与结束后汇总 |
| 运营后台 | 提供仪表盘、风险面板、风险详情、区域视图、门店、负责人、MySQL 数据、运行记录与设置页 |
| 证据接口 | `POST /api/collab/fetch-alert-closures` 查询告警闭环证据，使用 `alert_closures` 表和视图留存记录 |
| 本地可追溯 | 服务端生成 Pygal SVG 图表，通过 `push_runs` 留存运行记录，日报和告警生成结果可回看 |

## 系统架构

```mermaid
flowchart TD
    A["IoT 温度 / 批次效期 / 门店点检 / 售后投诉"] --> B[("MySQL 8")]
    B --> C["确定性规则引擎<br/>五维权重 + 单维下限 + 交叉信号"]
    C --> D["风险等级 / 分数 / 证据 / 规则建议"]
    D --> E["HTML 运营后台"]
    D --> F["城市日报 / 实时告警"]
    F --> G["本地卡片预览与运行留痕"]
    D --> H["告警闭环证据 API"]
```

核心设计是把“规则判定”和“分析表达”分开：规则层负责稳定地识别、量化风险并给出可解释建议；分析层只负责组织表达，不参与风险数字计算。本仓库默认关闭外部分析与推送，规则结果直接进入本地页面和预览记录。

## 界面预览

以下截图均为真实页面直接截取，分辨率为 1920×1080，点击图片可查看原图。

| 仪表盘：五级风险总览 | 风险面板：筛选与钻取 |
|:---:|:---:|
| [![仪表盘](demo/screenshots/01-dashboard.png)](demo/screenshots/01-dashboard.png) | [![风险面板](demo/screenshots/02-risk-panel.png)](demo/screenshots/02-risk-panel.png) |
| **风险详情：证据与处理闭环** | **风险详情：曲线与规则建议** |
| [![风险详情](demo/screenshots/03-risk-detail.png)](demo/screenshots/03-risk-detail.png) | [![风险证据](demo/screenshots/04-risk-evidence.png)](demo/screenshots/04-risk-evidence.png) |

<details>
<summary><b>展开其余 8 张截图</b></summary>
<br>

| 城市日报预览 | 运行留痕：本地预览结果 |
|:---:|:---:|
| [![城市日报预览](demo/screenshots/05-city-daily-preview.png)](demo/screenshots/05-city-daily-preview.png) | [![运行留痕](demo/screenshots/06-run-preview.png)](demo/screenshots/06-run-preview.png) |
| **四级区域视图** | **门店与区域经理管理** |
| [![区域视图](demo/screenshots/07-area-view.png)](demo/screenshots/07-area-view.png) | [![门店管理](demo/screenshots/08-store-management.png)](demo/screenshots/08-store-management.png) |
| **MySQL 原始数据** | **设置页：推送配置（录制留档）** |
| [![MySQL 数据](demo/screenshots/09-mysql-data-browser.png)](demo/screenshots/09-mysql-data-browser.png) | [![设置](demo/screenshots/10-settings-feishu.png)](demo/screenshots/10-settings-feishu.png) |
| **设置页：分析与归档（录制留档）** | **区域负责人管理** |
| [![Agent 设置](demo/screenshots/11-settings-agent-archive.png)](demo/screenshots/11-settings-agent-archive.png) | [![区域负责人](demo/screenshots/12-recipient-management.png)](demo/screenshots/12-recipient-management.png) |

</details>

## 风险规则

| 等级 | 分数 | 业务含义 | 建议处置时限 |
|---|---:|---|---|
| 严重风险 `severe` | 90–100 | 多个高危维度叠加，可能出现食安事件 | 立即处置并上报 |
| 高风险 `high` | 70–89 | 触碰冷链、过期原料或食安投诉底线 | 2 小时内 |
| 中风险 `medium` | 40–69 | 持续偏差、临期、点检缺失 | 当日闭环 |
| 低风险 `low` | 20–39 | 短时偏差、轻微投诉、少量离线 | 24 小时内确认 |
| 正常 `normal` | 0–19 | 未命中异常规则 | 保持节奏 |

## 配置说明

配置来自环境变量或根目录的 `.env`。发布模板只保留本地运行所需参数，不包含飞书应用凭据、Webhook、OpenAI/Codex 或其他 LLM 配置。

| 配置组 | 主要变量 / 选项 | 说明 |
|---|---|---|
| 数据库 | `DB_HOST`、`DB_PORT`、`DB_USER`、`DB_PASSWORD`、`DB_NAME` | 应用连接 MySQL 所需参数 |
| MySQL 初始化 | `MYSQL_ROOT_PASSWORD`、`DB_NAME`、`DB_USER`、`DB_PASSWORD` | 供 MySQL 容器首次初始化使用 |
| 应用 | `APP_SECRET_KEY`、`APP_TIMEZONE` | 会话签名密钥与时区，时区默认 `Asia/Shanghai` |
| 实时告警 | `realtime_enabled`、最低等级、扫描间隔、静默时段 | 在后台设置，控制本地扫描、暂存与汇总 |
| 模拟采集 | `SIMULATOR_ENABLED`、`SIMULATOR_INTERVAL_SECONDS`、`SIMULATOR_RADIUS_DAYS` | 控制模拟数据写入频率和围绕当天生成的时间窗 |

## 目录结构

```text
guming-food-safety-radar-bot/
├── app/                           # Flask 应用、风险规则、调度与后台模板
├── tests/                         # 单元测试、模板测试与项目结构契约
├── demo/                          # 封面、宣传片、实操视频、字幕与 12 张截图
│   └── screenshots/
├── docs/
│   └── PRD.md                     # 产品需求、规则口径与验收标准
├── knowledge/                     # 食安风险、投诉处置与表达知识
├── memory/                        # 记忆策略说明
├── contracts/                     # 任务与输出 JSON Schema
├── migrations/                    # 增量数据库迁移
├── runtime/                       # 运行期目录，仅保留 .gitkeep
├── scripts/
│   ├── demo/                      # 截图、视频与封面生成脚本
│   ├── agent/                     # 分析辅助入口
│   ├── tools/                     # 上下文、校验与记忆工具
│   ├── fetch_admin_divisions.py
│   ├── simulate_mysql.py
│   └── smoke.sh
├── schema.sql                     # MySQL 初始化表结构
├── requirements.txt
├── Dockerfile
├── compose.yaml                   # 应用与 MySQL 的本地 Compose
├── .dockerignore
├── .env.example                   # 仅本地运行参数
├── .gitignore
└── README.md
```

## 测试

在 Linux / macOS 的仓库根目录执行：

```bash
python3 -m compileall -q app tests scripts
PYTHONPATH=. python3 -m unittest discover -s tests -v
./scripts/smoke.sh
```

当前测试覆盖风险规则、区域拆分、飞书卡片、Agent 任务包与回退、记忆读写、后台模板、模拟器与调度逻辑。

## 文档导航

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 项目概览、快速开始、功能与界面预览 |
| [docs/PRD.md](docs/PRD.md) | 产品需求、评分规则、数据模型、页面规格与验收标准 |
| [demo/README.md](demo/README.md) | 演示素材清单与生成脚本说明 |
