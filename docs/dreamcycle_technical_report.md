# DreamCycle 自主知识进化系统技术报告

**文档类型**：工程技术报告
**适用系统**：DreamCycle 自主知识维护引擎（基于 ReAct 推理 + OpenViking 存储后端）
**版本**：0.1.0

---

## 摘要

DreamCycle 是一套面向团队知识资产的**自主进化维护系统**，以离线批处理形式运行，通过大语言模型驱动的 ReAct 推理循环对存储于 OpenViking 命名空间中的团队记忆（memory）执行周期性巡检、去重合并、过期清理、体系整合与新人友好性审查。本报告系统阐述 DreamCycle 的架构设计、执行模型、知识写入控制机制、与 SkillClaw 的关系及差异，并分析其当前能力边界。

与 SkillClaw 的技能（skill）进化流水线不同，DreamCycle 不维护可执行代码包，不具备版本归档、回滚、AB 验证或 HTTP 服务端点；其"进化"语义为：**LLM 自主发现知识退化（陈旧、冗余、缺失、碎片化）并通过 OpenViking 文件系统 API 直接修正**，辅以多层写入守卫实现质量防护。

---

## 1. 系统定位与设计目标

### 1.1 问题域

团队在长期协作中积累的知识文档面临以下退化模式：

| 退化模式 | 表现 | 影响 |
| --- | --- | --- |
| 语义冗余 | 多篇文档覆盖相同主题，表述不一致 | 检索噪声，新成员认知混淆 |
| 时效过期 | 工具链版本、人员角色、流程描述与现状脱节 | 误导性指引 |
| 碎片化 | 同一知识散落于多个分类和客户空间 | 无法形成可复用团队模式 |
| 新人不友好 | 缺乏入口文档，术语未解释 | 上手成本高 |

传统方案依赖人工定期巡检，执行成本高且覆盖率不稳定。DreamCycle 的设计目标为：**以 LLM 代替人工执行夜间知识巡检，在保守策略约束下自主修正退化，将人工介入限于审计而非执行。**

### 1.2 核心设计约束

| 约束 | 实现策略 |
| --- | --- |
| 不引入破坏性操作 | 删除替代为归档（`_archived/`），实质为路径迁移 |
| 偏好更新而非新建 | 写入守卫强制要求 `target_uri`（更新已有文档）或 `allow_create_reason`（新建需理由）|
| 去重优先于创建 | 同分类内 token 重叠 ≥ 55% 即拒绝新建，引导合并 |
| 不阻塞团队协作 | 仅在配置时间窗口内运行（默认 0:00–6:00），非持久化服务 |
| 不暴露内部维护痕迹 | 输出文本经 sanitize 过滤维护项目名称，临时诊断写入本地 report 而非团队空间 |

---

## 2. 系统架构

### 2.1 架构概览

```
┌─────────────────────────────────────────────────────────────────┐
│  CLI Entry (__main__.py)                                        │
│    --once │ --daemon │ --status │ --reset                       │
└────────┬────────────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────────────┐
│  Scheduler                                                      │
│    ├── ExecutionState (state.json, 持久化周期历史)               │
│    ├── Active window guard (时间窗口控制)                        │
│    └── Round execution (按 priority 排序执行 Job 序列)            │
└────────┬────────────────────────────────────────────────────────┘
         │  for each Job
         ▼
┌─────────────────────────────────────────────────────────────────┐
│  Job Layer (5 concrete jobs)                                    │
│    TeamOverview(10) → Dedup(20) → Cleanup(30)                   │
│    → Onboarding(40) → Consolidate(50)                           │
│    每个 Job 提供: system_prompt + TaskPlan                       │
└────────┬────────────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────────────┐
│  ReAct Engine                                                   │
│    ├── LLM call (Ark API, OpenAI-compatible)                    │
│    ├── Tool dispatch (tool_calls → execute → feedback)          │
│    ├── WorkingMemory (step trace)                               │
│    └── Termination: PLAN COMPLETE / turn budget / error limit   │
└────────┬────────────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────────────┐
│  Tool Layer                                                     │
│    viking_search  │ viking_read  │ viking_browse                │
│    viking_remember│ viking_forget│ list_customers                │
│    save_report    │ memory_audit │ memory_sanitize               │
└────────┬────────────────────────────────────────────────────────┘
         │  HTTP
         ▼
┌─────────────────────────────────────────────────────────────────┐
│  OpenViking Server                                              │
│    /api/v1/content/write │ /api/v1/content/read                 │
│    /api/v1/search/find   │ /api/v1/fs/ls │ /api/v1/fs/mv       │
└─────────────────────────────────────────────────────────────────┘
```

### 2.2 命名空间模型

DreamCycle 只维护**认证 user 自身的 user memory**。请求使用 OpenViking 的 user-relative
简写（`viking://user/...`），服务端会将其规范化到当前认证 user 自己的子树，因此所有操作都绑定到
请求所认证的身份，而非某个可能并不拥有的硬编码命名空间。存储路径遵循如下层级：

```
viking://user/memories/{category}/{slug}.md          # 本人 user memory 文档
viking://user/memories/_archived/{category}/{slug}.md # 归档（forget 操作目标）
viking://user/peers/{customer_id}/memories/           # 可选：单个 peer 的记忆
  {category}/{slug}.md
```

未设置 `customer_id` 时维护本人顶层 memory；设置后收窄到指定 peer 的 memory。所有写操作均受
`in_maintained_space()` 权限守卫约束：它对 URI 做结构化、memory-scoped 校验（同时接受简写与
服务端返回的 canonical 形式，并拒绝他人空间与任何非 memory 内容），确保只会操作本人的 user memory。

---

## 3. 执行模型

### 3.1 调度策略

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `active_start_hour` | 0 | 活跃窗口起始小时 |
| `active_end_hour` | 6 | 活跃窗口结束小时 |
| `max_rounds_per_day` | 3 | 每日最大轮次 |
| `round_interval_minutes` | 90 | 轮次间最小间隔 |
| `max_turns_per_job` | 30 | 单 Job 最大 LLM 交互轮次 |
| `max_consecutive_errors` | 3 | 连续错误上限，超过则中止当前 Job |

调度器支持三种运行模式：

- **once**：立即执行单轮，忽略时间窗口（适用于调试与 CI）
- **daemon**：持续运行，仅在活跃窗口内且未达每日轮次上限时执行
- **round**：在时间窗口内执行单轮

### 3.2 单轮执行流程

```
run_round():
  for JobClass in sorted(jobs, key=priority):
    job = JobClass()
    engine = ReActEngine(config, tools, system_prompt=job.get_system_prompt())
    plan = job.create_plan()
    result = engine.execute_plan(plan)     # ReAct 推理循环
    results.append(JobResult(job.name, status, duration, turns_used))
  state.record_round(results)              # 持久化至 state.json
```

### 3.3 ReAct 推理循环

单个 Job 的执行由 ReAct 引擎驱动，核心循环如下：

```
execute_plan(plan):
  messages = [system_prompt, user_message(formatted_plan)]
  while turns < max_turns:
    response = llm_call(messages)
    if response.tool_calls:                # ACT 阶段
      for call in tool_calls:
        result = tool_registry.execute(call.name, call.arguments)
        messages.append(tool_result)
    elif "PLAN COMPLETE:" in response.text: # 完成信号
      break
    else:                                   # THINK/REFLECT 阶段
      messages.append(assistant_message)
      if no_progress:
        messages.append(nudge_message)
  return execution_result
```

终止条件（满足任一）：全部任务完成、LLM 输出 `PLAN COMPLETE:` 信号、轮次预算耗尽、连续错误达阈值。

---

## 4. 作业（Job）体系

### 4.1 作业定义

| 作业 | 优先级 | 职责 | 关键操作 |
| --- | --- | --- | --- |
| TeamOverview | 10 | 维护团队概况文档（成员、角色、项目） | search + read 现有概况 → remember 更新 |
| Deduplication | 20 | 发现语义冗余记忆并合并 | browse 分类 → read 候选 → remember 合并版 → forget 冗余版 |
| Cleanup | 30 | 清理过期/临时记忆 | browse + read → 判断时效性 → forget 归档 |
| Onboarding | 40 | 审查新人友好性 | browse 全局结构 → 检查入口文档 → remember 补充缺失 |
| Consolidate | 50 | 从客户空间提炼通用模式至团队空间 | list_customers → browse/read 客户空间 → remember 到团队空间 |

### 4.2 作业优先级设计

优先级编排遵循**依赖拓扑**原则：TeamOverview 先行确保团队基础信息准确，为后续去重和清理提供上下文；Consolidate 最后执行，因其需要前序作业清理后的干净状态作为输入。

---

## 5. 知识写入控制机制

### 5.1 多层防护体系

DreamCycle 的"质量门"并非集中式流水线，而是分布在写入路径上的多层守卫：

```
LLM 决策 → VikingRememberTool.execute()
  │
  ├── Layer 1: 文本清洗（sanitize）
  │     移除维护项目名称等内部标识符，防止信息泄露
  │
  ├── Layer 2: 临时内容拦截
  │     检测诊断报告、巡检结果等临时性输出，引导至 save_report
  │
  ├── Layer 3: 新建准入控制
  │     无 target_uri 时强制要求 allow_create_reason
  │     已有同分类文档时检查 token overlap ≥ 55% 则拒绝
  │
  ├── Layer 4: 命名空间权限守卫
  │     in_maintained_space() 校验 URI 归属
  │
  └── Layer 5: 策略提示词约束（软控制）
        SHARED_MEMORY_POLICY + WRITE_POLICY 嵌入 system_prompt
        指导 LLM 偏好更新、避免冗余创建
```

### 5.2 归档而非删除

`VikingForgetTool` 实现的"遗忘"操作实质为路径迁移：

```
viking://user/memories/pattern/foo.md
  → viking://user/memories/_archived/pattern/foo.md
```

通过 OpenViking 的 `POST /api/v1/fs/mv` 接口执行。原始文档在归档路径下保持完整可读，提供事后审计与手动恢复的可能性。

---

## 6. LLM 调用规范

### 6.1 模型配置

| 参数 | 默认值 | 环境变量 |
| --- | --- | --- |
| Base URL | `https://ark.cn-beijing.volces.com/api/v3` | `LLM_BASE_URL` / `OPENAI_BASE_URL` |
| Model | `ep-20260625144348-h9bt9`（Ark 端点） | `LLM_MODEL` / `OPENAI_MODEL` |
| API Key | — | `LLM_API_KEY` / `OPENAI_API_KEY` |
| Temperature | 0.3 | `LLM_TEMPERATURE` |
| Max Tokens | 4096（可覆盖至 128000） | `LLM_MAX_TOKENS` |
| Timeout | 120s | — |

### 6.2 调用方式

采用 `httpx.Client` 直接调用 OpenAI-compatible `/chat/completions` 端点，传入完整 tool schema 列表以支持 function calling。不经过 SkillClaw 代理，不依赖会话录制。

### 6.3 错误处理

- 连续错误计数器：达到 `max_consecutive_errors`（默认 3）时中止当前 Job，记录 `JobStatus.ERROR`
- 无重试机制：单次 LLM 调用失败即计入错误计数
- 工具执行异常：捕获并包装为 `ToolResult(success=False, error=str(e))`，反馈给 LLM 自行修正

---

## 7. 状态持久化

### 7.1 执行状态

文件：`~/.dreamcycle/state.json`

```json
{
  "last_run_date": "2026-06-11",
  "last_run_time": "2026-06-11T22:30:00+00:00",
  "rounds_today": 2,
  "total_cycles": 47,
  "history": [
    {
      "date": "2026-06-11",
      "time": "...",
      "round": 2,
      "jobs": [
        {"name": "team_overview", "status": "success", "duration": 45.2, "turns": 8},
        {"name": "dedup", "status": "success", "duration": 62.1, "turns": 15}
      ]
    }
  ]
}
```

保留最近 90 条历史记录，超出后截断最旧条目。调度器据此判断今日是否已达轮次上限。

### 7.2 日志体系

| 输出 | 路径 | 格式 |
| --- | --- | --- |
| 控制台 | stdout | 人类可读，带色彩 |
| 运行日志 | `~/.dreamcycle/logs/dreamcycle.log` | 结构化 JSON，50MB × 10 轮转 |
| 执行追踪 | `~/.dreamcycle/logs/trace.log` | 详细 agent 执行轨迹 |
| 诊断报告 | `~/.dreamcycle/reports/` | Markdown，时间戳命名 |

---

## 8. 与 SkillClaw 的对比分析

### 8.1 能力矩阵

| 维度 | SkillClaw | DreamCycle |
| --- | --- | --- |
| 进化对象 | 可执行技能代码（Markdown 描述 + 行为定义） | 团队知识文档（纯 Markdown 记忆） |
| 运行模式 | 持久化 HTTP 服务 + 周期循环 | CLI 批处理 / 离线 daemon |
| 版本管理 | 单调递增版本号 + 完整字节归档 | **无**（仅 `created_at` 时间戳） |
| 回滚能力 | API 触发回滚（旧字节发新版） | **无**（归档路径需手动恢复） |
| 验证机制 | 客户端经验回放 + AB 测试 + 发布/拒绝门限 | **无**（依赖写入守卫 + 策略提示词） |
| 人工复核 | 灰区转人工 + 自动提醒 | **无** |
| HTTP 端点 | `GET /skills/{name}/versions`、`POST /skills/{name}/rollback` 等 | **无** |
| 去重机制 | LLM 两阶段语义去重（渐进式披露） | Token overlap ≥ 55% 硬拒绝 + LLM 软引导 |
| LLM 调用 | 经 `AsyncLLMClient` 含重试/stream 回退 | 直连 Ark API，无重试 |
| 存储后端 | OSS / Nacos / Viking / Local | Viking（经 HTTP API） |
| 会话录制 | 依赖代理录制用户会话作为进化输入 | 不需要（无会话概念） |

### 8.2 架构关系

两系统共享 OpenViking 存储后端，可共用 Python 虚拟环境（`run.sh` 中引用 SkillClaw 的 `.venv`），但在运行时完全独立：

- SkillClaw 是持久化服务，DreamCycle 是批处理进程
- SkillClaw 通过代理录制用户会话并据此进化技能；DreamCycle 不依赖外部输入，完全自主巡检
- DreamCycle 的 LLM 调用直连 Ark，**不经过 SkillClaw 代理**（避免自身维护操作被录制为技能素材）

### 8.3 能力缺口评估

基于 SkillClaw 已实现的增强机制，DreamCycle 存在以下可参照的能力缺口：

| 缺口 | 风险等级 | 说明 |
| --- | --- | --- |
| 无版本归档 | 中 | LLM 误改高价值文档后无法精确恢复，仅依赖 OpenViking 自身可能的快照能力 |
| 无回滚入口 | 中 | 归档路径虽保留旧文档，但无自动化恢复流程 |
| 无 AB 验证 | 低 | 知识文档非可执行代码，难以定义客观的"更好/更差"指标 |
| 无人工复核出口 | 中 | LLM 对高争议性合并/清理决策无法上报 |
| 无 LLM 调用重试 | 低 | 连续错误直接中止 Job，可能因临时网络问题浪费窗口时间 |

---

## 9. 配置体系

### 9.1 配置结构

```python
DreamCycleConfig
  ├── OpenVikingConfig     # endpoint, api_key, account, agent_id, customer_id
  ├── LLMConfig            # base_url, api_key, model, max_tokens, temperature
  ├── SchedulerConfig      # active_hours, rounds, interval, max_turns, max_errors
  └── LogConfig            # log_dir, report_dir, state_file, rotation
```

基于 `pydantic-settings`，支持环境变量 + `.env` 文件加载，自动探测 `~/.dreamcycle/.env`。

### 9.2 关键环境变量

| 变量 | 说明 |
| --- | --- |
| `OPENVIKING_ENDPOINT` | OpenViking 服务地址 |
| `OPENVIKING_API_KEY` | 认证密钥 |
| `OPENVIKING_AGENT_ID` | Agent 标识（默认 `dreamcycle`） |
| `OPENVIKING_CUSTOMER_ID` | 客户隔离标识 |
| `LLM_MODEL` | LLM 模型端点 |
| `LLM_API_KEY` | LLM 认证 |
| `SCHEDULER_ACTIVE_START_HOUR` | 活跃窗口起始 |
| `SCHEDULER_ACTIVE_END_HOUR` | 活跃窗口结束 |
| `SCHEDULER_MAX_ROUNDS` | 每日最大轮次 |

---

## 10. 依赖与部署

### 10.1 运行时依赖

| 依赖 | 版本要求 | 用途 |
| --- | --- | --- |
| `httpx` | ≥ 0.25.0 | HTTP 客户端（LLM 调用 + OpenViking API） |
| `pydantic` | ≥ 2.0 | 配置模型 |
| `pydantic-settings` | ≥ 2.0 | 环境变量绑定 |
| `python-dotenv` | ≥ 1.0 | `.env` 文件加载 |

无 Web 框架依赖，无数据库依赖，无异步运行时依赖（LLM 调用为同步 httpx）。

### 10.2 部署模式

- **开发/调试**：`python -m dreamcycle --once --jobs dedup,cleanup`
- **生产**：`run.sh`（daemon 模式，systemd / cron 托管）
- **容器化**：共享 SkillClaw 镜像，仅切换入口命令

---

## 11. 总结

DreamCycle 以"LLM 即维护员"的范式实现团队知识资产的自主进化，其设计在保守性与自主性之间取得平衡：通过多层写入守卫和策略提示词约束 LLM 的操作边界，通过归档替代删除保留审计路径，通过离线批处理避免干扰在线协作。

当前系统的核心优势在于零外部依赖的轻量部署和即插即用的作业扩展体系；核心局限在于缺乏版本管理、回滚能力和人工复核出口——这些在 SkillClaw 中已通过版本归档、API 回滚和 HITL 灰区升级机制实现，可作为 DreamCycle 后续增强的参照方案。
