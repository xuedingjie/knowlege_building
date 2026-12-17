[English](README.md) | [简体中文](README.zh-CN.md)

# ProofKB

**面向 AI 原生工程团队的渐进式、`origin/master` 纯净、证据驱动工程知识库与爆炸半径引擎。**

零向量数据库、零常驻服务、零强制 `pip` 运行时依赖（默认纯 Python 3 标准库 + SQLite FTS5，可选装 **双通道 Tree-sitter AST** 引擎并支持零依赖自动降级）。

---

## 为什么传统文档与普通向量 RAG 在 PRD / 技设阶段会失灵？

当工程师或 AI 编程智能体在多语言微服务仓库中评审 PRD、编写技术方案时，最容易引发 P0 线上故障的恰恰是普通 Wiki 和切片 RAG 看不见的隐性耦合：跨仓库共享表的多写手、跨语言 Redis 锁协议冲突（`WRONGTYPE`）、源码存在但生产已停运的僵尸定时任务、以及未克隆入工作区的在线服务。

| 维度 | 传统 Wiki（Confluence / Notion / 巨型 MD） | 普通向量 RAG | **ProofKB** |
| --- | --- | --- | --- |
| **事实来源** | 几个月前人工撰写的口述文档 | 对过期文档或脏分支做切片向量化 | **`origin/master` 纯净 `git archive`** 内存直扫 + 提交 SHA 锚定 |
| **跨仓爆炸半径** | 全靠老员工口口相传 | 语义相似度漏掉精确写表与跨服务调用边 | **双通道 AST + 确定性 SQLite 事实图谱**（`table_refs`、`locks`、`entrypoints`、`enums_constants`、`call_edges`，独立保留 `doc_comment` 与非可执行 `comment_signals`） |
| **跨语言锁隐患** | 等到线上报错才暴露 | 切片把加锁调用点打散在不同文档块 | **自动检测 `WRONGTYPE` 锁冲突**（如 Java Redisson Hash 撞 Go `SetNX` String） |
| **在跑 vs 休眠分诊（`E1 ≠ E2`）** | 把文档里所有任务都当在跑 | 把已停运死代码检索出来误导设计 | **结构化 SQLite `e1_runtime` 表（`04-impact/e1-runtime.json`）** 自动打标 `[E1 RUNNING]` / `[E1 STOPPED]` / `[E1 DORMANT]` / `[E1 RISK_ON]` + `known_gap` 注册表 |
| **AI 上下文效率** | 动辄塞进数千行文档导致注意力腐烂 | Top-K 碎片拼接，漏掉关键守卫条件 | **`L0 → L1 → L2 → L3` 原子卡片（`<= 260` 行）**，按触发器 `TRG-XX` 精准路由 |
| **运维与接入成本** | 人工维护成本高、难以门禁化 | 向量库 + Embedding API + 同步常驻进程 | **单个本地 SQLite 文件**，纯 Python 标准库，秒级接入 CI 门禁 |

---

## 核心架构总览

```mermaid
flowchart LR
    SRC["多语言业务代码仓 (origin/master)"] -->|"git archive (只读内存流)"| PC["ProofCore SQLite + FTS5"]
    KB_L0["L0: INDEX.md 总导航"] --> KB_L1["L1: 术语消歧与业务域卡"]
    KB_L1 --> KB_L2["L2: 单轨链路与影响面矩阵"]
    KB_L2 --> KB_L3["L3: 历史雷区与防漏剧本"]
    KB_L0 -.->|"索引与门禁校验"| PC
    E1["E1 只读运行态预检 (RUNNING vs STOPPED)"] --> TRIAGE["E1 vs E2 活度分诊"]
    PC --> TRIAGE
    KB_L3 --> TRIAGE
    TRIAGE -->|"kb.py prd-check / impact / explore"| CARD["6 段式需求对齐卡"]
```

---

## 60 秒快速上手（克隆后立即运行 AcmeShop 演示）

仓库自带 100% 虚构的多语言电商示例 **AcmeShop**（`examples/acmeshop/`，包含 Java + Go + Python 三个源码仓与完整 L0–L3 知识库），内置：三语言直写共享表 `wallet_account`、Java Redisson Hash 与 Go `SetNX` String 的跨语言 `WRONGTYPE` 锁冲突、Java→Go Feign 调用边、`[E1 RUNNING]` 与 `[E1 STOPPED]` 任务对照，以及未克隆生产风控网关 `risk-gateway-prod`。

克隆仓库并执行以下命令即可在 60 秒内完整体验（需要 **Python 3.10+**；Linux/macOS 请使用 `python3`）：

```bash
git clone https://github.com/xuedingjie/knowlege_building.git
cd knowlege_building
python engine/build_proofcore.py --config examples/acmeshop/kb/kb.config.json --scan-working-tree
python engine/kb.py --config examples/acmeshop/kb/kb.config.json prd-check "用户申请部分退款同时退还优惠券并扣减钱包余额"
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --table wallet_account
python engine/kb.py --config examples/acmeshop/kb/kb.config.json validate --strict-size
```

运行后你将直接看到：
- **`prd-check`** 自动命中 `TRG-01`..`TRG-03`，标出 P0 现存缺陷（`LM-COM-01` 跨语言锁 `WRONGTYPE` 冲突、`LM-COM-02` 退款缺幂等键）、揭示 `wallet_account` 三语言写手与 Java→Go `call_edges`、输出 `PRD-01..04` 追问探针与 `TD-01..05` 必覆项、区分在跑与停运任务，并提示未克隆服务 `risk-gateway-prod`。
- **`impact --table wallet_account`** 精确反查出 `acme-order-java`、`acme-billing-go` 与 `acme-promo-py` 三方写入口。
- **`validate --strict-size`** 执行全套 CI 质量门禁（Frontmatter 校验、域卡触发器双向一致、100% 雷区索引、零断链/断锚点、零孤儿卡、单卡行数上限以及 `WRONGTYPE` 锁文档覆盖校验）。

完整演示说明请见 [examples/acmeshop/README.md](examples/acmeshop/README.md)。

---

## 4 步将这套方法论复制到你自己的公司代码库

### 第 1 步：一键脚手架初始化知识库与 Agent Skill

```bash
python engine/kb.py init --target ./docs/kb --code-root ./repos --name "MyCompany" --with-skill .
```

命令会在 `./docs/kb/` 生成标准 `L0 → L3` 卡片骨架与 `kb.config.json`，并可选安装 `SKILL.md` 让你的 AI 编程工具在需求分析、技设和排雷前自动检索 ProofKB。

### 第 2 步：配置 `kb.config.json` 并构建 ProofCore

按你们团队的真实业务域、核心共享表、Java 包前缀/前端 API 前缀、服务名与仓库映射、未克隆服务盲区和 `TRG-XX` 触发器编辑 `docs/kb/kb.config.json`（完整字段参考 [docs/config-reference.md](docs/config-reference.md)），然后从 `origin/master` 扫描构建静态事实图谱：

```bash
python engine/build_proofcore.py --config docs/kb/kb.config.json
```

> ProofCore 默认仅通过 `git -C <repo> archive --format=tar <default_ref>` 将主分支代码流式读入内存，**绝不**执行 `git checkout` 或改动工作区，也绝不把未合并的特性分支污染进权威事实库。
>
> **可选双通道 Tree-sitter AST 升级**（`pip install tree-sitter tree-sitter-language-pack`）：安装后默认 `--parser auto` 自动启用双通道 AST——通道 A 精准剔除注释死代码与过时谎言注释，杜绝写表/锁/路由误报；通道 B 独立保留枚举与入口的 `doc_comment` 业务含义，并将“线上一定要关闭”/被注释验签守卫/有效 TODO 存入非可执行表 `comment_signals`。未安装依赖时自动无感降级为纯标准库 `--parser regex`。

### 第 3 步：使用 AI Agent 提示词套件完成冷启动、红蓝对抗与盲测回放

直接按顺序把 `agent-kit/prompts/` 下的 4 份标准化 Prompt 交给你的 AI 代理执行：

1. [`agent-kit/prompts/01-bootstrap-kb.md`](agent-kit/prompts/01-bootstrap-kb.md) — 基于 ProofCore 扫描结果和真实源码，生成业务域卡、单轨链路卡、影响面矩阵与首批雷区卡。
2. [`agent-kit/prompts/02-redteam-hardening.md`](agent-kit/prompts/02-redteam-hardening.md) — 四轨红蓝对抗加固（口语化检索压测、域/链路缺漏补扫、ProofCore 提取器盲点审计、跨域知识图谱连通审计），把检索召回率从 ~60% 拉升到 95%+ 并挖出隐藏 `LIVE-BUG` 与 `LATENT-TRAP`。
3. [`agent-kit/prompts/03-prd-blind-replay.md`](agent-kit/prompts/03-prd-blind-replay.md) — 用公司历史真实 PRD 或事故复盘单做盲测回放，校验 `prd-check` 召回率并补齐盲区。

### 第 4 步：可选 E1 生产活度分诊与 CI 质量门禁

- 按 [`agent-kit/prompts/04-e1-liveness-and-maintenance.md`](agent-kit/prompts/04-e1-liveness-and-maintenance.md) 使用**严格只读**生产查询（从库 / 调度中心只读 API / 日志检索）标注 `[E1 RUNNING]` 与 `[E1 STOPPED]`，并避开日志 0 命中误判陷阱。
- 将以下门禁接入 PR / 合并主干流水线，彻底杜绝文档腐烂：

```bash
# 方案 A：CI 已检出业务源码仓时的全量门禁（校验 ProofCore + WRONGTYPE 锁覆盖 + SHA 保鲜）
python engine/build_proofcore.py --config docs/kb/kb.config.json
python engine/kb.py --config docs/kb/kb.config.json validate --strict-size
python engine/kb.py --config docs/kb/kb.config.json freshness --strict

# 方案 B：纯文档 PR 流水线（未检出源码仓时仅校验卡片结构、行数、链接与孤儿卡）
python engine/kb.py --config docs/kb/kb.config.json validate --cards-only --strict-size
```

---

## 核心 CLI 命令速查

| 命令 | 作用 |
| --- | --- |
| `engine/build_proofcore.py --config <cfg> [--parser auto\|tree-sitter\|regex]` | 全量扫描 `origin/master` 多仓事实（双通道 AST 或零依赖降级）+ 索引 KB 卡片与 `e1_runtime` |
| `engine/build_proofcore.py --config <cfg> --cards-only` | 仅本地秒级重索引 Markdown 卡片与 `e1-runtime.json` 到已有 SQLite（< 1s） |
| `engine/kb.py init --target <dir> --code-root <repos>` | 初始化公司知识库骨架与 AI Agent Skill |
| `engine/kb.py --config <cfg> prd-check "<需求描述>"` | 新需求一键排雷：输出命中触发器、共享表写手、锁冲突、`call_edges`、雷区、E1 活度与盲区 |
| `engine/kb.py --config <cfg> explore "<主题>" --depth l1\|l2\|l3\|all` | 按层级渐进检索知识卡片与 ProofCore 源码事实 |
| `engine/kb.py --config <cfg> impact --table\|--lock\|--enum\|--trigger\|--repo\|--endpoint <目标>` | 按表名、锁前缀、枚举、触发器、仓库或接口反查跨仓爆炸半径 |
| `engine/kb.py --config <cfg> validate --strict-size [--cards-only]` | 执行严格校验门禁（结构、链接、锚点、孤儿卡、行数、触发器一致、`WRONGTYPE` 覆盖） |
| `engine/kb.py --config <cfg> freshness --strict` | 对比卡片锚定 SHA 与当前 `origin/master`，发现过期文档 |

---

## 仓库目录结构

```text
proofkb/
├── engine/                       # 双通道 AST（可选 Tree-sitter）+ 零依赖标准库与 SQLite FTS5 引擎
│   ├── ast_extractor.py          # 双通道 AST 注释掩码 + 附着文档注释索引 + comment_signals
│   ├── config_loader.py          # kb.config.json 加载器与零配置域推断
│   ├── build_proofcore.py        # 只读 git archive 多语言扫描器、E1 与卡片索引器
│   └── kb.py                     # CLI 入口：init / prd-check / explore / impact / validate / freshness
├── templates/                    # 可直接复用的 L0-L3 卡片模板与 kb.config.example.json
├── agent-kit/                    # 通用 AI 编程代理 Skill 与 4 阶段冷启动/维护提示词
│   ├── SKILL.md                  # AI 代理接入规范
│   ├── AGENTS.snippet.md         # 可直接嵌入仓库 AGENTS.md / CLAUDE.md 的路由片段
│   └── prompts/                  # 01-bootstrap / 02-redteam / 03-prd-replay / 04-e1-liveness
├── examples/acmeshop/            # 开箱即运行的 Java + Go + Python 完整演示与 L0-L3 知识库
├── docs/                         # 深度指南文档
│   ├── methodology.md            # ProofKB 四大工程支柱方法论手册
│   ├── config-reference.md       # kb.config.json 完整配置参考与多语言示例
│   └── migration-from-legacy-docs.md # 从 Confluence/Notion/旧 Markdown 平滑迁移指南
├── tests/                        # pytest 单元与端到端测试套件
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

---

## 延伸阅读

- [方法论手册（Methodology）](docs/methodology.md) — 深入拆解 L0–L3 原子拓扑、`origin/master` 静态事实图谱、`E1 ≠ E2` 活度分诊与四轨对抗红蓝演练。
- [配置参考（`kb.config.json`）](docs/config-reference.md) — 全字段类型、默认值、发现优先级与 Java/Go/PHP/Python/TS 多语言配置范例。
- [旧文档库平滑迁移指南](docs/migration-from-legacy-docs.md) — 如何与存量 Notion/Confluence/旧 Wiki 并行验收后优雅切换，不丢历史备份。
- [AI 代理技能定义（`agent-kit/SKILL.md`）](agent-kit/SKILL.md) — 将 ProofKB 接入你的 AI 编程工作流。
- [AcmeShop 演示说明](examples/acmeshop/README.md) · [安全策略](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [MIT 协议](LICENSE)
