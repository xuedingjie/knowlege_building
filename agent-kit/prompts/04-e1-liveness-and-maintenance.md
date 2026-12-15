# Prompt 04 · E1 生产活度分诊、双轨盲审闭环与合并后反腐维护

> **解决三大长期痛点**：
> 1. **源码 vs 生产割裂**：代码里 50 个定时任务、20 个开关，到底哪些是正在跑的实弹（`E1 RUNNING`），哪些是早已停运的僵尸代码（`E1 STOPPED`）？
> 2. **AI 单轨自查盲区**：改完知识库或业务代码后，自己审自己极易陷入隧道视野，修 X 带出 Y。
> 3. **知识库半年变废纸**：代码天天合并主干，如何把知识库更新变成低成本、机器门禁兜底的常态闭环？

---

## 模块 A · E1 生产活度只读分诊 Prompt（RUNNING vs STOPPED）

```markdown
请对 `<KB_ROOT>` 中标注为 `UNVERIFIED` 或待复核的定时任务、动态开关、老客户端版本与外部回调入口，执行一轮 **只读 E1 生产活度分诊**，并把脱敏结论回写至 `<KB_ROOT>/04-impact/e1-runtime-card.md` 及相关影响面卡片。

### 绝对安全与脱敏红线（违反任一条立即中止）
1. **严格只读（Read-Only）**：仅允许使用已授权的只读查询工具/只读账号/脱敏导出的生产快照（配置中心只读导出、调度平台状态列表、网关版本统计、只读库聚合计数、日志只读检索）；**严禁执行任何生产写操作、改配置或手动触发任务**。
2. **零密钥 / 零 PII 入库**：绝对禁止将生产密码、AccessKey、PrivateKey、Webhook Secret、Token、数据库连接串、内网敏感 IP、真实用户手机号/身份证/银行卡/姓名/订单原文写入任何 Markdown 卡片或提交记录；只允许保留脱敏后的状态标签、布尔/枚举语义与聚合比例。
3. **警惕日志 0 命中假阴性（SLS / ELK / Loki / APM）**：
   - 绝不能凭"某日志库查 7 天 0 条记录"就断言接口/任务无流量！
   - 必须核查 4 类假阴性来源：(a) 采样率或留存窗口过短；(b) 业务打了独立 Logstore/Topic；(c) 异常被 `catch` 吞错或静默降级无日志；(d) 月结/年结/退款/客诉等低频长周期触发。
   - 只有通过**双源交叉印证**（例如：网关全量访问统计为 0 + 调度中心状态为 `STOPPED` 或目标表近 90 天增量记录为 0），才允许标记为 `E1 STOPPED` / 休眠。

### 分诊执行步骤
1. 从 `04-impact/dual-repo-crons-scanners.md`、`04-impact/switches-config-matrix.md`、`04-impact/client-contracts.md`、`04-impact/landmines/` 抽出全部待核实项。
2. 逐项归入以下 4 个明确标签之一，并注明采证来源与采集日期：
   - `E1 RUNNING`（实弹：调度运行中 / 线上持续有流量 / 开关生效中）
   - `E1 STOPPED`（休眠死口子：调度已停 / 副本为 0 / 双源证实无流量；标注"不误启"）
   - `NOT_CONFIGURED`（源码有实现，但生产网关/调度平台未配置挂载）
   - `UNVERIFIED (known_gap)`（暂缺只读权限或证据不足，保留门禁阻断，绝不拍脑袋降级）
3. 回写 `<KB_ROOT>/04-impact/e1-runtime-card.md`：
   - 每条实弹与休眠项写成单条紧凑 bullet（`<= 220` 字符），且必须带行内 `[E1 RUNNING | TRG-XX]` 或 `[E1 STOPPED | TRG-XX]` 标签；
   - 同步更新 `dual-repo-crons-scanners.md`、`switches-config-matrix.md` 的 E1 列，以及 `landmines/` 中受活度影响的 `LIVE-BUG` vs `LATENT-TRAP` 判定。
4. 跑通 `build_proofcore.py --cards-only` 与 `kb.py validate --strict-size`，并在输出中附脱敏自检结果（确认 0 密钥、0 PII、0 原始内网敏感地址）。
```

---

## 模块 B · 多轮隔离双轨盲审闭环 Prompt（防偏离 & 防修 X 带出 Y）

> 适用于：**大规模 KB 改造收口、核心架构设计评审、或触及资金/权限/并发锁/状态机/外部契约的高风险代码变更**。主脑与独立只读审查代理（例如隔离上下文的独立大模型或本地 `claude` CLI）双轨交叉盲审。

```markdown
请对本次变更（`<变更范围/PR/KB卡片列表>`）启动 **多轮隔离双轨盲审闭环（Multi-Round Isolated Dual-Track Blind Review）**。

### 审校规则与裁决纪律
1. **隔离上下文盲审**：每轮向独立只读审查代理（不给它传递主脑的推导过程，只给：目标契约/红线 + 变更 Diff + 只读代码/KB 权限）下发盲审任务，重点揪出三类问题：
   - **偏离目标**：是否越界修改无关模块、偷偷改变业务口径或遗漏跨仓调用方；
   - **隐蔽缺陷**：并发锁/事务顺序、幂等/超付、状态机撕裂、越权/验签/多租户漏洞、老端兼容破坏、E1/E2 证据混淆；
   - **过度防御（Anti-Over-Engineering）**：无依据抽象、僵尸兼容分支、重复判空/吞错、对 `E1 STOPPED` 死口子瞎堆逻辑。
2. **主脑绝不当传声筒（源码实证裁决）**：
   - 审查代理提出的**每一条**问题，主脑在采纳前必须亲自打开对应的 `file:line` 复核源码、测试与 KB 事实；
   - 明确标注每条意见的裁决结果：`CONFIRMED`（实证确认）/ `FALSE_POSITIVE`（误报/漏搜，附反证）/ `PREFERENCE`（纯主观风格偏好，驳回）。
3. **分诊门禁（频次 × 严重度）**：
   - 对每条 `CONFIRMED` 缺陷按「发生频率 (1–10) × 严重程度 (1–10)」打分；
   - 乘积 **`< 5`**：仅记录为后续观察 Issue，**不动代码**（防过度修补）；
   - 乘积 **`>= 5`**：必须纳入本轮返修清单。
4. **多轮新鲜隔离复审闭环（防修 X 带出 Y）**：
   - 只要本轮存在乘积 `>= 5` 的确认缺陷并完成返修，除主脑亲核修复段源码外，**必须启动全新隔离上下文的下一轮盲审（Round 2, Round 3...）**，重点盯防返修引入的新回归与相邻边界漏洞；
   - **放行唯一条件**：连续进入某一轮全新隔离盲审，经主脑逐条源码复核后，确认乘积 `>= 5` 的真实缺陷为 **0**，且所有测试与 KB 校验门禁全部绿灯。
```

---

## 模块 C · 合并主分支后的常规反腐维护闭环（Post-Merge Anti-Rot Loop）

建议将以下 4 步固化为团队 PR 合并前自检或每周定时巡检任务（耗时仅 2–5 分钟）：

```markdown
请在功能合入默认主分支（或定期巡检）时执行 ProofKB 知识反腐闭环：

1. **变化侦测**：运行 `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`，定位 `repos` 中已滞后于最新 `origin/master`（或 `origin/main`）的卡片，并结合 `git log <old_sha>..<new_sha> --stat` 检查是否触及：
   - 核心共享表新增/删除写手或字段反转；
   - 分布式锁 Key/类型变更或新增定时任务/MQ 消费者；
   - 状态机枚举、老客户端契约、动态开关默认值/热刷新行为变更；
   - 已有 `LIVE-BUG` 已彻底修复，或评审中暴露出新的 `LIVE-BUG`/`LATENT-TRAP`。
2. **按真实断言定点更新（禁止只改日期假刷新）**：
   - 仅当卡片中的具体事实断言经源码逐条核实仍成立或已同步修订后，才更新 Frontmatter 的 `repos` 新 12 位 SHA 与 `updated` 日期；
   - 同步移除已确认彻底修复且生产稳定运行的旧 `LIVE-BUG`，防止陈旧告警污染 `prd-check`。
3. **按需重建索引**：
   - 仅改卡片文档：`python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json --cards-only`
   - 源码有结构性变更（新表/新锁/新任务/新接口）：`python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json`
4. **过双门禁提交**：
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size`（必须 0 Errors）
   - `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`（必须 0 Stale）
```
