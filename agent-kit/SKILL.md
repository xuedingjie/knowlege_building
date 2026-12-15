---
name: project-kb
description: Use when a user asks to consult or search the project's ProofKB progressive knowledge base, screen a new requirement or PRD for hidden landmines and cross-repo blast radius, look up business chains / shared tables / Redis locks / enums / switches, perform E1 production liveness triage (RUNNING vs STOPPED/dormant), or update and validate KB cards and ProofCore indexes. 触发场景：查知识库、新需求排雷、PRD 盲区探测、业务链路/共享表写手/分布式锁/枚举/开关反查、E1 生产活度分诊、ProofCore 检索、更新与校验知识库卡片。
---

# `project-kb` — 渐进式工程知识库（ProofKB）操作 Skill

> **部署说明**：将本文件放到你的 Agent Skill 目录（如 `.agents/skills/project-kb/SKILL.md`、`.claude/skills/project-kb/SKILL.md` 或 `.cursor/rules/`），并将下方 `<KB_ROOT>` 与 `<ENGINE_DIR>` 替换为项目实际路径（常见默认：`docs/kb` 与 `docs/kb/tools` 或 `proofkb/engine`）。

## 1. 何时必须激活本 Skill

- 拿到新需求、产品一句话想法、PRD 或技术重构提案，需要快速做**跨仓影响面排查、隐藏雷区探测与待拍板盲区对齐**；
- 需要反查某张核心表的**全部跨仓写手**、某把 Redis 锁的**跨语言协议与 `WRONGTYPE` 风险**、某个枚举/状态/开关的**全仓消费方**；
- 需要做 **E1 生产活度分诊**（区分 `E1 RUNNING` 实弹链路 vs `E1 STOPPED` / 休眠死口子）；
- 功能上线、重构合入主分支或新发现高危雷区后，需要**更新知识库卡片、重建 ProofCore 索引并过确定性校验门禁**。

## 2. 标准命令速查（CLI First）

> 执行前优先使用项目根目录的 `kb.config.json`（若引擎脚本位于 `<KB_ROOT>/tools/` 且与 `kb.config.json` 同域，可按实际路径调整）：

```bash
# A. 新需求 / PRD 一键盲区探测（6 段式对齐卡首筛，最常用入口）
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json prd-check "<需求描述或 PRD 摘要>"

# B. 按层级渐进探索（l1=域/术语, l2=链路/影响面, l3=雷区/E1/剧本, all=全层）
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json explore "<主题/表名/术语/TRG-XX>" --depth l2

# C. 反向爆炸半径反查（支持 6 种锚点，可加 --json 供程序解析）
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --table <table_name>
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --lock <lock_prefix>
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --trigger <TRG-XX>
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --repo <repo_name>
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --endpoint <api_or_job>
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json impact --enum <enum_name>

# D. 更新卡片后的增量索引刷新与双门禁校验
python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json --cards-only
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size
python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict

# E. 源码大变更或新增活跃仓库后的全量 ProofCore 重建
python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json
```

## 3. L0 → L3 渐进披露工作流（严格控制上下文）

**严禁一次性地毯式读取整个 `<KB_ROOT>` 目录！** 必须按以下 4 步逐层下钻，并在证据足够时立即停止扩张：

1. **Step 0 — CLI 首筛**：先跑 `prd-check` 或 `explore --depth l1`，拿回命中的 `TRG-XX`、相关卡片路径、`LIVE-BUG`/`LATENT-TRAP` 摘要、E1 预检项与 `known_gap`。
2. **Step 1 — L0/L1 定界**：按需只读 `<KB_ROOT>/01-glossary/README.md`（排除字段反转/概念混淆）以及命中的 1–2 张 `02-domains/*.md` 域卡。
3. **Step 2 — L2 精准下钻**：只打开 `prd-check` / 域卡指明的 `03-chains/track-*.md` 与 `04-impact/*.md`（共享表/锁、任务竞争、客户端契约、动态开关、鉴权回调、known_gap），并按需用 `impact --table/--lock/--enum` 拿 ProofCore 机器实证。
4. **Step 3 — L3 活度分诊与源码抽检**：读 `04-impact/e1-runtime-card.md` 区分 `E1 RUNNING`（实弹）与 `E1 STOPPED`（死口子），对照 `04-impact/landmines/` 与 `05-playbooks/` 输出 6 段式对齐结论，并对核心写入/锁/状态变更路径按 `repo:file:line` 抽检最新主分支源码复核。

### 停止条件（Stop Conditions）
满足以下全部条件即停止继续扫卡，直接输出结论或进入方案设计：
- 命中的全部 `TRG-XX` 都有对应域卡/影响面/雷区核实结果；
- 触及的核心共享表、分布式锁与异步扫描器已通过 `impact` 拿到全仓写手清单；
- 相关任务/开关已完成 `E1 RUNNING` vs `E1 STOPPED` 活度分诊（或显式标记为待补证 `known_gap`）；
- 关键业务代码路径已按真实 `file:line` 抽检核实，无未解释矛盾。

## 4. 必须遵守的 5 条铁律（Five Iron Rules）

1. **绝不把 `E2` 源码默认值当 `E1` 生产真相**：代码里有某定时任务、配置默认值或接口分支，只能证明"代码存在（E2）"，不能证明"生产正在跑（E1）"；反之，单时间窗日志 0 命中也不等于生产无流量（警惕采样、留存期、独立日志库、静默吞错与低频场景假阴性）。
2. **绝不隐瞒或编造 `known_gap`**：遇到未克隆仓库、无只读权限的云配置或全仓实证不存在的能力，必须原样标红 `known_gap` 并列出开工前补证责任人，严禁脑补"应该有现成接口"。
3. **只对实弹重兵设防，不为死口子过度设计**：确认处于 `E1 STOPPED` / `NOT_CONFIGURED` 的历史休眠任务，只需声明"不误启"，严禁浪费工时为其堆砌新特性或兼容封装。
4. **严禁任何密钥、凭证与 PII 进入知识库**：更新 E1 卡片或雷区时，只记录脱敏后的运行态标签（`RUNNING`/`STOPPED`）、布尔开关语义、版本占比或结构化锚点，绝不贴真实密码、Token、Key、手机号、身份证或客户原文。
5. **改卡必过确定性双门禁**：任何对 `<KB_ROOT>` 卡片的增删改，结束前必须跑通 `build_proofcore.py --cards-only` → `kb.py validate --strict-size` → `kb.py freshness --strict`，零 Error 方可交付。
