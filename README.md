# DreamCycle

<div align="center">

## 面向团队知识资产的自主维护 Agent（ReAct + OpenViking）

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Pydantic](https://img.shields.io/badge/Config-Pydantic%20v2-E92063.svg?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![OpenViking](https://img.shields.io/badge/Storage-OpenViking-7EE7D5.svg)](https://github.com/volcengine/OpenViking)
[![English](https://img.shields.io/badge/README-English-111827.svg)](./README.en.md)

**用 LLM 代替人工执行夜间知识巡检，在保守策略约束下自主修正团队记忆的退化。**

</div>

---

## 目录

- [DreamCycle 是什么](#dreamcycle-是什么)
- [设计约束](#设计约束)
- [维护任务](#维护任务)
- [系统架构](#系统架构)
- [安装](#安装)
- [配置](#配置)
- [命令行](#命令行)
- [个人来源与团队目标](#个人来源与团队目标)
- [与 teamEvolver 的关系](#与-teamevolver-的关系)
- [项目结构](#项目结构)
- [开发](#开发)

---

## DreamCycle 是什么

团队长期协作沉淀的知识文档会持续退化：语义冗余、时效过期、碎片化、新人不友好。人工定期巡检成本高、覆盖率不稳定。

DreamCycle 是一套**自主知识维护引擎**，以离线批处理形式运行：通过 LLM 驱动的 ReAct 推理循环，对存储在 OpenViking 命名空间中的团队记忆（memory）执行周期性巡检、去重合并、过期清理、体系整合和新人友好性审查。

它的"进化"语义是：**LLM 自主发现知识退化并通过 OpenViking 文件系统 API 直接修正**，辅以多层写入守卫保证质量。DreamCycle 只维护 memory，不维护可执行技能包，也不提供版本归档、回滚、A/B 验证或 HTTP 服务端点——这些属于技能进化流水线（见 [teamEvolver](https://github.com/leoriczhang/teamEvolver)）。

---

## 设计约束

| 约束 | 实现策略 |
| --- | --- |
| 不引入破坏性操作 | 删除替换为归档（`_archived/`），本质是路径迁移 |
| 偏好更新而非新建 | 写入守卫强制要求 `target_uri`（更新）或 `allow_create_reason`（新建需理由）|
| 去重优先于创建 | 同分类内 token 重叠 ≥ 55% 即拒绝新建，引导合并 |
| 不阻塞团队协作 | 仅在配置的时间窗口内运行（默认 0:00–6:00），非持久化服务 |
| 不暴露维护痕迹 | 输出经 sanitize 过滤维护项目名，诊断写入本地 report 而非团队空间 |

---

## 维护任务

一轮维护按 `priority` 从小到大依次执行以下 Job：

| 优先级 | Job | 作用 |
| --- | --- | --- |
| 10 | `team_overview` | 维护团队成员列表、角色和活跃项目概览（基础，最先跑） |
| 20 | `deduplication` | 发现并合并重复或高度相似的团队记忆 |
| 30 | `cleanup` | 归档陈旧或过期的团队记忆 |
| 40 | `onboarding_check` | 校验团队空间对新成员可发现、可用 |
| 50 | `consolidate` | 从多个 peer 记忆中提炼共性模式，去标识后沉淀为团队记忆（机会性，最后跑）|

可用 `--jobs` 只跑其中一部分，例如 `dreamcycle --once --jobs team_overview,deduplication`。

---

## 系统架构

```mermaid
flowchart TB
    CLI["CLI 入口 (--once / --daemon / --status / --reset)"]
    Scheduler["Scheduler<br/>时间窗口守卫 · 周期历史 state.json"]
    Jobs["Job 层<br/>team_overview → dedup → cleanup → onboarding → consolidate"]
    ReAct["ReAct 引擎<br/>Planner + Memory + Tool 循环"]
    Tools["Viking 工具<br/>search / read / browse / remember / forget + 写入守卫"]
    Viking["OpenViking<br/>团队记忆命名空间"]

    CLI --> Scheduler
    Scheduler --> Jobs
    Jobs --> ReAct
    ReAct --> Tools
    Tools --> Viking
```

- **Scheduler**：按时间窗口决定是否执行，把每轮结果写入 `state.json`，按 priority 顺序驱动 Job。
- **Job 层**：每个 Job 提供 system prompt 和 TaskPlan，描述该类退化的巡检与修正目标。
- **ReAct 引擎**：Planner 规划、Memory 维护上下文、按工具调用循环推进，直到完成或达到 `max_turns`。
- **Viking 工具**：读工具可跨用户检索；写/归档工具受限于认证用户自己的 memory，绝不触碰 resources / skills / sessions。

---

## 安装

```bash
git clone https://github.com/leoriczhang/dreamcycle.git
cd dreamcycle
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .
```

依赖仅 `httpx` / `pydantic` / `pydantic-settings` / `python-dotenv`，无重型运行时。

---

## 配置

复制 `.env.example` 为 `.env`（或 `~/.dreamcycle/.env`）后按需填写。所有配置均通过环境变量注入，不写死身份：

```bash
cp .env.example .env
```

关键项：

| 变量 | 说明 |
| --- | --- |
| `OPENVIKING_ENDPOINT` | OpenViking 服务地址 |
| `OPENVIKING_API_KEY` | 团队 Key，唯一写入目标；account / user 留空时从该 Key 解析 |
| `OPENVIKING_SOURCE_API_KEYS` | JSON 数组，个人 Key 列表，仅作经验读取来源 |
| `OPENVIKING_CUSTOMER_ID` | 可选，指定单个 peer 后维护范围收窄到该 peer 的 memories |
| `DREAMCYCLE_LLM_BASE_URL` / `DREAMCYCLE_LLM_API_KEY` / `DREAMCYCLE_MODEL` | LLM 直连配置 |
| `DREAMCYCLE_START_HOUR` / `DREAMCYCLE_END_HOUR` | 活跃时间窗口（默认 0–6 点）|
| `DREAMCYCLE_ROUNDS` / `DREAMCYCLE_ROUND_INTERVAL` | 每个窗口跑几轮、间隔多少分钟 |
| `DREAMCYCLE_MAX_TURNS` / `DREAMCYCLE_MAX_ERRORS` | 单个 Job 最多 LLM 轮次、连续错误上限 |

不要把真实 Key 写入仓库；`.env` 已在 `.gitignore` 中，只提交 `.env.example` 模板。

---

## 命令行

```bash
dreamcycle --once      # 立即跑一轮（默认）
dreamcycle --daemon    # 常驻守护，仅在活跃窗口内工作
dreamcycle --status    # 查看状态与最近历史
dreamcycle --dry-run   # 只规划不执行，预览各 Job 的任务
dreamcycle --reset     # 清空本地状态（state.json / logs / reports）
dreamcycle --reset --remote   # 同时清空远端团队空间
dreamcycle --reset --dry-run  # 预览将清理的内容

dreamcycle --once --jobs team_overview,deduplication  # 只跑指定 Job
dreamcycle --env-file /path/to/.env                   # 指定 env 文件
```

也可用仓库根目录的 `./run.sh`，它会自动激活 venv、加载 `.env` 后转发参数给 `python -m dreamcycle`。

---

## 个人来源与团队目标

DreamCycle 采用"多个人来源 + 单团队目标"的读写模型：

- **团队 Key（`OPENVIKING_API_KEY`）** 是唯一写入目标，所有归档/更新都绑定到它解析出的 user 空间。
- **个人 Key（`OPENVIKING_SOURCE_API_KEYS`）** 只作读取来源。`consolidate` 等 Job 从多个个人空间检索共性经验，去标识后写入团队空间，避免把个人偏好直接发布成团队 SOP。
- 检索工具支持 `all` scope：同时查团队目标与每个个人来源；读取工具按来源用户路由，团队 Key 不越权访问个人空间的写操作。

---

## 与 teamEvolver 的关系

DreamCycle 是独立可运行的引擎。[teamEvolver](https://github.com/leoriczhang/teamEvolver) 内置一个**可选**的 DreamCycle 集成层，它本身不实现维护逻辑，只负责：

- 从 teamEvolver 的 sharing 配置注入 OpenViking / LLM 环境变量；
- 按需拉起 `dreamcycle --daemon` 或触发 `dreamcycle --once`；
- 暴露 `/trigger-dreamcycle` 与 `/trigger-dreamcycle/status` 接口。

该集成在 teamEvolver 中默认关闭，需要显式开启并保证本机可运行 `dreamcycle`。两者也可以完全独立使用——直接配置 `.env` 后用本项目 CLI 运行即可。

---

## 项目结构

```text
dreamcycle/
├── dreamcycle/
│   ├── __main__.py       # CLI 入口
│   ├── config.py         # 环境变量 / .env 配置
│   ├── scheduler.py      # 时间窗口调度与周期状态
│   ├── jobs/             # 5 个维护 Job
│   ├── react/            # ReAct 引擎（planner / memory / engine）
│   ├── tools/            # OpenViking 工具与写入守卫
│   └── reset.py          # 本地 / 远端状态清理
├── docs/
│   └── dreamcycle_technical_report.md   # 技术报告
├── tests/
├── .env.example
├── run.sh
└── pyproject.toml
```

更完整的架构、执行模型与写入控制机制见 [docs/dreamcycle_technical_report.md](./docs/dreamcycle_technical_report.md)。

---

## 开发

```bash
python -m pip install -e .
python -m pytest -q
```

---

## License

MIT
