# Prompt 03 · 历史/近期真实 PRD 盲测回放（Blind PRD Replay Test）

> **核心检验标准**：知识库好不好用，不看写得多漂亮，只看一件事——**拿 2–3 份公司真实踩过坑的历史 PRD（或即将评审的复杂新 PRD），蒙住已有技术方案、代码分支与复盘记录，只凭「原始产品描述 + ProofKB」，能否提前撞出当年上线前/上线后才暴露的隐蔽大坑？**

---

## 盲测设计 3 条硬纪律

1. **严格信息隔离（防剧透作弊）**：执行盲测的 Agent（或隔离 Subagent）**禁止读取**历史需求对应的技术方案文档、git feature 分支、PR Review 记录或事故复盘文档；它能看到的只有两样东西——**(a) 原始 PRD / 一句话需求描述**，以及 **(b) `<KB_ROOT>` 知识库与 ProofKB CLI**。
2. **客观标准答案（Ground Truth）由主脑/人类独立评分**：等盲测 Agent 交卷（输出完整 6 段式对齐卡）之后，再由主脑/人类翻开真实历史技术方案与事故/评审记录，逐条比对「提前命中」「部分提示」「彻底漏网」。
3. **漏网归因必须修"一整类盲区"，禁止打单点补丁**：每条漏网项必须追问"为什么这套结构没抓到这一类问题？"——补齐对应触发器、单轨删步清单、通用 `PRD-XX`/`TD-XX` 探针或 `known_gap` 规则，绝不为某一个历史需求的专有名词写死特判。

---

## 复制给 AI 的完整盲测回放指令

```markdown
请你作为主控官，组织对 `<KB_ROOT>` 的 **真实 PRD 盲测回放（Blind PRD Replay Evaluation）**，检验知识库在真实业务战场上的盲区拦截能力。

### 输入材料（由我提供 2–3 个真实样本）
- 样本 1：
  - 原始 PRD / 需求描述：`<粘贴原始产品描述，剥离技术结论>`
  - Ground Truth 参照路径（仅评分阶段可读，盲测阶段严格屏蔽）：`<历史技设/评审/复盘文档或 commit 列表>`
- 样本 2：
  - 原始 PRD / 需求描述：`<...>`
  - Ground Truth 参照路径：`<...>`
- （可选）样本 3：`<...>`

---

### Phase 1 · 隔离盲测答题（每个样本启动独立隔离上下文，禁止读 Ground Truth）
对每个样本，按以下**严格无剧透 SOP** 生成一份 6 段式对齐卡：
1. 只依据「原始 PRD 描述」，运行：
   `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json prd-check "<需求描述>"`
2. 严格按 `L0 → L1 → L2 → L3` 渐进打开命中的卡片，按需执行 `kb.py impact --table/--lock/--enum/--trigger/--endpoint` 补充反查。
3. **全程禁止**搜索或读取 Ground Truth 目录、历史 feature 分支或事故复盘文档。
4. 在限定 Token 预算内（尽量 <= 8 次文件读取），严格按 `05-playbooks/requirement-exploration.md` 模板输出完整 **6 段式需求影响对齐卡**，必须明确写出：
   - 识别出的隐藏业务/账务/状态机/老端盲区（对应 `PRD-XX`）；
   - 识别出的跨仓写手、分布式锁冲突、扫表竞争与 `LIVE-BUG`/`LATENT-TRAP`；
   - 识别出的 `E1 RUNNING` vs `E1 STOPPED` 分诊与 `known_gap`；
   - 给出需要向产品/架构/运维追问的 Top 5–10 尖锐问题。

---

### Phase 2 · 揭榜评分与漏网根因解剖（主脑打开 Ground Truth 对照）
盲测交卷后，读取每个样本的 Ground Truth（真实设计评审记录、返工点、线上故障或漏改项），提炼出每个样本的 **8–15 个关键真实踩坑点（Ground Truth Landmines）**，逐条盲评：

| 踩坑点 ID | 真实踩坑/评审关键点 | 盲测判定（HIT / PARTIAL / MISS） | 命中的 KB 路径或漏网根因分类 |
| --- | --- | --- | --- |
| `GT-1` | ... | `HIT` / `PARTIAL` / `MISS` | （见下方 6 类根因） |

**6 类系统性漏网根因（严禁归咎于"AI 没猜到"）**：
1. **Trigger 路由失灵**：`kb.config.json` 缺少该类口语别名或高危模式未抽象成 `TRG-XX`；
2. **术语/语义反转盲区**：产品措辞与代码字段含义相反，`01-glossary/README.md` 未登记；
3. **单轨删步/反向过滤缺失**：复用旧链路跳步骤或共用主表，但 `03-chains/` 缺少对应单轨卡或删步破坏表；
4. **ProofCore 静态事实断链**：漏抽了某个跨仓写手、锁、定时任务、外部回调或前端 API 映射；
5. **通用探针覆盖不足**：属于跨项目普遍成立的 PRD/技设盲区，但 `prd-blindspot-probes.md` 或 `tech-design-mustcovers.md` 尚无该类探针；
6. **未登记 `known_gap`**：属于未克隆仓或全仓缺失能力，却未入库导致 AI 盲目乐观。

---

### Phase 3 · 类别级加固与干净复验
1. 针对所有 `MISS` 与 `PARTIAL` 条目，按**类别根因**而非个案名词升级知识库（更新 `kb.config.json`、域卡/链路卡/雷区卡/探针卡），严禁把测试题答案照抄进卡片。
2. 跑通确定性门禁：
   - `python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json --cards-only`
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size`
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`
3. 重跑 `prd-check` 验证结构召回提升，并输出最终**盲测成绩单**：
   - 每个样本的召回率（`HIT / Total` 与 `(HIT + 0.5*PARTIAL) / Total`）；
   - 本轮新补齐的系统性能力类别清单；
   - 建议纳入回归基准的长期盲测题集。
```
