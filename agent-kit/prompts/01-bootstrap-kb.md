# Prompt 01 · 从零初始化（Bootstrap）企业级 ProofKB 渐进式知识库

> **适用场景**：你刚刚把 ProofKB 引擎与 `templates/` 复制进公司工作区，拥有多个活跃代码仓（后端微服务、定时任务仓、前端/客户端仓），想让 AI（单 Agent 分波次，或多 Agent 并行）在数小时内从真实 `origin/master`（或 `origin/main`）源码冷启动出一套 **零幻觉、有源码锚点、100% 过确定性门禁** 的 L0–L3 工程知识库。

---

## 使用前准备（人工确认 3 分钟）

1. 克隆当前仍在维护的活跃仓库到统一 `code_root`（如 `../repos`），确保每个活跃仓已 `git fetch origin` 到最新默认主分支。
2. 复制 `templates/` 到目标目录（如 `docs/kb/`），复制 `templates/kb.config.example.json` 为 `docs/kb/kb.config.json`。
3. 填写 `kb.config.json` 的基础字段：`project_name`、`code_root`、`active_since`、`java_package_prefixes`（如有 Java 服务）、`fe_api_prefixes`、`uncloned_known_gaps`（未克隆但业务强相关的仓库名）。

---

## 复制给 AI 的完整指令（可直接粘贴）

```markdown
你是本次 ProofKB 渐进式工程知识库的架构师与主构建负责人。请严格基于本工作区的真实代码仓库（E2 源码主分支 + ProofCore SQLite 静态索引）为我们初始化一套完整的 L0–L3 工程知识库。

### 上下文路径（按实际替换）
- KB 根目录：`<KB_ROOT>`（例如 `docs/kb`）
- 配置文件：`<KB_ROOT>/kb.config.json`
- ProofKB 引擎：`<ENGINE_DIR>`（包含 `build_proofcore.py` 和 `kb.py`）
- 活跃代码仓根目录：`<CODE_ROOT>`（例如 `../repos`）

### 不可逾越的 5 条红线
1. **100% 源码实证，零脑补**：每条表写手、分布式锁、状态枚举、回调验签、动态开关与雷区，必须给出精确的 `repo:path:line`（且尽量引用最新默认主分支 commit SHA）；源码里看不到的内容一律写入 `04-impact/known-gaps.md`，严禁猜想。
2. **证据分层严守边界**：仅源码可见的事实一律标 `evidence: E2`；涉及生产开关真值、定时任务是否在跑、老端版本分布的字段在 E1 采集前一律标 `UNVERIFIED (known_gap)`，绝不把源码默认值写成线上现状。
3. **单卡体积红线**：每张卡片控制在 `<= 220` 行（硬门禁 `260` 行），表格单元格内绝不使用未转义 `|` 管道符，所有站内相对链接必须真实存在且从 `INDEX.md` 可达。
4. **领域触发器双向一致**：每张 `02-domains/*.md` 的 Frontmatter `triggers` 集合必须与正文出现的 `TRG-XX` 完全一致；每条 `LM-*` 雷区必须标注 `LIVE-BUG` 或 `LATENT-TRAP` 与行内 `TRG-XX`，且 100% 登记在 `04-impact/landmines/README.md`。
5. **零泄密**：绝不把真实密钥、私钥、数据库连接串、生产密码、客户 PII 写入任何卡片。

---

### 分波次执行计划（支持单 Agent 串行或主脑 + 多 Subagent 并行）

#### Wave 0 · 盘点活跃仓 & 生成首版 ProofCore SQLite（主线程串行）
1. 扫描 `<CODE_ROOT>` 下全部仓库，识别活跃仓（近 `active_since` 有提交）、归档/只读老仓与未克隆仓；记录每个活跃仓的默认主分支最新 12 位 `SHA`。
2. 基于仓库分布与高频共享表，完善 `<KB_ROOT>/kb.config.json`：
   - 划分 `3–8` 个正交业务域写入 `domains`（保留 `platform-runtime`）；
   - 补全 `core_tables`、`service_repo_map`、`url_hint_repo_map`、`uncloned_known_gaps`；
   - 按本司真实高风险模式调整/扩展 `triggers`（建议 `6–14` 个 `TRG-XX`，附丰富的中英文 `aliases`）。
3. 运行全量静态索引构建：
   `python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json`
4. 审查 `_proofcore/index.sqlite` 的统计输出：重点列出 **跨仓多写手表 Top 20**、**所有分布式锁前缀及底层数据类型（Redisson Hash vs SET NX String）**、**全量定时任务/MQ 消费入口**、**前端→后端调用边与高频核心枚举**。

#### Wave 1 · 术语消歧与业务域路由卡（L1，可按域并行）
> 若支持多子代理，可按业务域 1:1 并行派发只读源码探索 + 写卡；单代理则逐域完成。
1. 编写 `01-glossary/README.md`：只收真正危险的同名字段语义反转、否定前缀开关、跨服务枚举值碰撞、金额单位差异（分/元）及「受理 ≠ 入账 ≠ 完结」「停账 ≠ 停通知」实证对照。
2. 为 `kb.config.json` 中每个域编写 `02-domains/<domain>.md`：
   - 写清域职责、权威主表与旁路写手摘要、关键不变量、高风险 `TRG-XX` 下钻路由；
   - Frontmatter `repos` 绑定真实 `repo@<12位SHA>`；
   - 确保正文 `TRG-XX` 与 Frontmatter `triggers` 完全一致。

#### Wave 2 · 横切反向影响面与核心单轨链路（L2，可按专题并行）
1. 用真实 ProofCore 查询结果（`kb.py impact --table / --lock / --enum / --endpoint`）填充 7 张横切影响面卡：
   - `04-impact/change-triggers.md`（与 `kb.config.json` 全部 `TRG-XX` 对齐）
   - `04-impact/shared-resources-locks.md`（跨仓多写手表 + 跨语言锁协议 + `WRONGTYPE` 冲突实查结果）
   - `04-impact/dual-repo-crons-scanners.md`（全仓定时任务/MQ 扫表 SQL 条件与潜在双扫冲突，E1 状态暂标 `UNVERIFIED`）
   - `04-impact/client-contracts.md`（真实 App/H5/小程序/开放 API 前缀、序列化脆弱点与版本兼容契约）
   - `04-impact/switches-config-matrix.md`（高风险动态开关、源码默认值、热刷新 vs 静态注入实证、否定开关警示）
   - `04-impact/auth-crypto-callbacks-config.md`（真实网关鉴权过滤器、Webhook 验签实现、PII 加解密与多租户上下文透传）
   - `04-impact/known-gaps.md`（明确登记未克隆仓、全仓实证缺失能力、待补 E1 项）
2. 挑选公司最核心、最容易出事故的 `2–5` 条主业务轨道，分别编写 `03-chains/track-<name>.md`（必含：轨道谓词与反向过滤、五层终态边界、删步破坏清单、共享写手与锁），并全部链接进 `03-chains/README.md`。

#### Wave 3 · 历史雷区提炼、剧本定制与 L0 总导航收口（L3 + L0）
1. 基于 Wave 1–2 源码实查发现的真实缺陷与架构陷阱（例如：事务内释放锁、事务内调外部 RPC、未反向过滤的扫表 SQL、跨语言锁混用、验签吞错、前端隐藏后端未拦等），按域编写 `04-impact/landmines/<domain>-mines.md`：
   - 每条编号唯一（`LM-<DOMAIN>-01`...），带 `LIVE-BUG` 或 `LATENT-TRAP`、严重度、行内 `TRG-XX`、精确源码锚点与避坑动作；
   - 100% 汇总索引至 `04-impact/landmines/README.md`。
2. 结合本司工程规避重点，微调 `05-playbooks/` 下 4 张剧本卡，确保全部链接为合法站内链接。
3. 更新 `INDEX.md` 与 `README.md`，确保全库 **0 孤岛卡片**（从 `INDEX.md` 出发 BFS 可达每一张 `.md`）。

#### Wave 4 · 确定性校验与烟雾测试（强门禁）
依次执行并粘贴真实命令与结果，全部通过才算冷启动完成：
1. `python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json --cards-only`
2. `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size`（必须 `passed: true`，0 Errors）
3. `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`（必须 0 stale / 0 unknown repo）
4. 用 3 个贴近本司真实业务的口语化需求跑 `kb.py --config <KB_ROOT>/kb.config.json prd-check "<需求>"`，验证输出的相关性、零噪声与低截断。

完成后输出精炼交付报告：卡片总数、覆盖活跃仓数、发现的高危雷区 Top 5、显式 `known_gap` 清单及全部校验命令退出码。
```
