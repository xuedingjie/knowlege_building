# Prompt 02 · 4 轨对抗红队加固（从 v1 60% 召回到 95%+ 召回）

> **为什么要做红队加固？**
> 刚冷启动完的 v1 知识库，往往在"工程师用表名/类名查"时表现不错，但一遇到**产品经理口语化描述、跨服务隐式调用、静态提取器漏抓的非常规写法、或卡片间的隐式断裂**，召回率会骤降到 50%–65%。
> 本剧本用 **4 条隔离视角对抗红队（可 4 个只读 Subagent 并行攻击，主脑逐条按源码复核后集中修根因）**，把知识库打磨到生产级 95%+ 精准召回。

---

## 复制给 AI 的完整红队加固指令

```markdown
请对 `<KB_ROOT>` 刚建成的 v1 ProofKB 知识库执行 **4 轨对抗红队审计（Adversarial Red-Team Hardening）**。

### 核心执行原则
- **4 轨视角隔离**：优先并行派发 4 个只读红队子代理（分别承担 Track A / B / C / D），禁止互相抄答案；单代理场景按 4 轨依次切换对抗视角执行。
- **主脑裁决铁律**：红队提出的每一条漏召回、提取盲区或图文矛盾，主脑在动手修改前，必须先按 `file:line` 或实际命令亲自复核实证，剔除误报与主观偏好。
- **治本不治标**：发现某类失误时，优先修系统性根因（触发器别名、提取器正则/映射、域卡交叉链接、术语消歧词条、通用探针规则），绝不为单个测试题硬编码补丁。

---

### Track A · 口语化业务检索攻击（Colloquial Retrieval Attack）
**攻击目标**：模拟不懂代码/表名的产品经理、客服、运营与新入职研发，构造 **15–20 条高度口语化或模糊的真实业务提问**，覆盖全部业务域与高风险触发器（例如："用户已退款为什么还收到扣款提醒""老版 App 看不到新状态会不会闪退""跳过人工审核直接发单会出什么事""能不能直接给用户换绑账号""这个定时任务停了没"）。

**执行动作**：
1. 对每条口语查询分别运行：
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json prd-check "<口语问题>"`
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json explore "<口语问题>" --depth all`
2. 逐题打分并归因：
   - **漏召回（False Negative）**：该命中的 `TRG-XX`、核心雷区、关键 `known_gap` 或单轨卡没出现；
   - **误召回/噪声挤压（False Positive）**：无关通用词（如"状态""配置""优化"）把无关卡片或雷区顶进 Top-5，挤掉了真正相关的卡片；
   - **同义词断层**：产品黑话与代码英文/表名脱节。
3. **输出**：问题清单 + 缺失的 `aliases`/卡片 `keywords` + 噪声停用词或权重偏差建议。

---

### Track B · 域卡与单轨链路盲区扫荡（Domain & Chain Gap Sweep）
**攻击目标**：抽查 `<CODE_ROOT>` 中最高频修改的业务模块（可用 `git log --since=<active_since> --name-only` 找出变更热点 Top 30 文件），反查知识库是否真正覆盖了这些"天天在改、最容易出事"的核心代码。

**执行动作**：
1. 对照活跃仓变更热点与 ProofCore 的 `table_refs` / `entrypoints` / `locks`，找出：
   - **热点孤儿模块**：代码频繁改动，但在 `02-domains/` 与 `03-chains/` 里零提及的业务流；
   - **删步与反向过滤遗漏**：某条 `track-*.md` 只写了正向 Happy Path，未列出哪些存量 Job/报表/回调依赖其中间副产物；
   - **沉默雷区**：源码中明显存在的高危模式（长事务调外部 HTTP、锁放于 `@Transactional` 内部、`catch (Exception e) {}` 静默吞错、无 `WHERE status=?` 全字段更新、公网接口缺权限/租户校验），却未登记为 `LIVE-BUG`/`LATENT-TRAP`。
2. **输出**：带精确 `repo:file:line` 证据的缺失链路/缺失雷区补录表。

---

### Track C · ProofCore 静态提取器盲区审计（Extractor Blind-Spot Audit）
**攻击目标**：检查 `build_proofcore.py` 是否因项目特有的技术栈习惯，系统性漏抽了关键静态事实。

**执行动作**：
1. 核对 `<KB_ROOT>/_proofcore/index.sqlite` 各表覆盖率，并随机抽取 3–5 个核心仓库人工 `rg` 对比：
   - **表写手漏抽**：是否漏掉了 MyBatis XML 动态表名、JPA `@Table`、原生 JDBC/SQLBuilder、ORM 别名或跨库前缀（`db.table`）？
   - **锁漏抽**：是否漏掉了自研锁注解（如 `@DistributedLock`）、Lua 脚本锁、DB 悲观锁 `SELECT ... FOR UPDATE` 或其他语言（Go/Python/Node）的锁封装？
   - **入口与调用边漏抽**：是否漏掉了前端代理前缀、内部 RPC/Feign/gRPC、定时任务框架注解（Spring `@Scheduled`/XXL-JOB/Quartz/K8s CronJob）或 MQ 消费者注解？
   - **配置映射缺口**：`service_repo_map`、`url_hint_repo_map`、`frontend_isolation_prefixes` 是否存在未映射导致调用边断裂的服务？
2. **输出**：配置补齐项（优先改 `kb.config.json`）与提取器改进建议（附真实漏抽 `file:line` 反例）。

---

### Track D · 跨领域知识图谱一致性审计（Cross-Domain Graph Audit）
**攻击目标**：从全局结构审查卡片之间是否存在矛盾、断链、孤岛或信息陈旧漂移。

**执行动作**：
1. 检查交叉一致性：
   - `02-domains/*.md` 中的写手/锁/触发器，是否与 `04-impact/shared-resources-locks.md`、`dual-repo-crons-scanners.md`、`change-triggers.md` 存在说法冲突？
   - `01-glossary/README.md` 提到的反转字段或枚举碰撞，是否在对应域卡/客户端契约卡有呼应？
   - `04-impact/known-gaps.md` 登记的缺失能力或未克隆仓，是否已同步配置到 `kb.config.json` 的 `capability_known_gaps` / `uncloned_known_gaps`，从而保证 `prd-check` 自动弹出？
   - 是否存在超长臃肿卡片（逼近 260 行）、重复粘贴大段同一表格、或将 `E2` 猜测写成 `E1` 事实的越级表述？
2. **输出**：跨卡矛盾清单、瘦身拆分建议与图谱补链清单。

---

### 收口与量化复测（主脑执行）
1. 汇总 4 轨经源码复核确认的真实缺陷，按「影响面 × 频次」排序，分批修复 `kb.config.json` 与 KB 卡片。
2. 重新执行：
   - `python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json`
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size`
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`
3. 重跑 Track A 的全部 15–20 条口语攻击用例，输出**加固前后对比表**（召回率、误召回降幅、关键雷区/盲区首屏命中率）。
```
