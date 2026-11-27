---
name: change-verification
description: Post-implementation machine-supervision pipeline for both AI-authored and human-authored code diffs. Runs deterministic diff scope/redline gate, Gate 3 isolated blind review for spec drift and over-engineering, layered executable verification (TDD/BDD/Hypothesis/Quint/invariants SQL) with 5-way failure attribution, delivery doc closeout, and dual-channel (manual + merge-to-master) knowledge & verification-asset sedimentation.
---

# 变更实现后的验证与交付

AI 编写和人工编写的代码都要用真实的 `git diff` 做这套验证。先找出超出范围的改动、与规格不符的实现、不必要的防御代码和遗漏的并发测试，再把验收证据和仍未解决的风险交给人决定。

- 变更流程入口见 [engineering-change](../engineering-change/SKILL.md)。
- 盲审规则见 [blind-review.md](../engineering-change/references/blind-review.md)。
- 各类风险的红线见 [redline-index.md](../engineering-change/references/redline-index.md)。
- 集中存放的验证资产见 docs/70-验收与验证资产/README.md（工作区 `docs/70-验收与验证资产/README.md`）。

## 实现后的五步验证与交付

### 第 1 步 · 用脚本检查改动范围和红线

对每个有改动的仓库运行下面的命令。默认用三点写法 `base...head`，以 merge-base 为起点，只检查本分支的改动。默认主分支是 `main` 的仓库，把 `--base` 改为 `origin/main`。

```powershell
python tools/engineering-change/diff_gate.py --repo <仓库路径> --base origin/master --head HEAD --whitelist "<白名单>" --blacklist "<黑名单>"
```

- 遇到 `BLOCKING` 项，必须修好才能继续。脚本会拦下以下情况。
  - 命中黑名单，或提交临时 `.sql` 文件。
  - 使用 `INSERT IGNORE`，或用遇到冲突时不更新任何值的 upsert。
  - 使用 `forceUnlock`，或对跨语言共用的 String 锁键误用 Redisson `getLock`。
  - 在 E2E 中用 `waitForTimeout` 固定等待。
- 每条 `WARN` 都要说明是从哪里来的、为什么保留，或者修正。这些提醒包括以下情况。
  - 超出白名单，或新增 `FOR UPDATE`。
  - 无法从源码静态解析 Redisson 锁键，或调用 `unlock` 前没检查锁归属。
  - 日志没脱敏，或在仓库里擅自加了过程文档。

### 第 2 步 · 关口 3 盲审

T3，以及涉及核心代码或共享资源的 T2，必须按规则做关口 3 隔离盲审。见 [blind-review.md](../engineering-change/references/blind-review.md)。

固定输入包括已确认的 PRD 和技术设计，其中包括 `R-*` 和 `IMPL-*`，还包括实际的 `git diff base...head` 和第 1 步的 `diff_gate.py` 报告。

1. 对照 `R-*` 和 `IMPL-*`，查漏做的要求、写反的条件和与原要求不符的行为。
2. 查计划外的改动、不必要的防御代码、已经用不到的兼容分支和重复校验。
3. 确认测试确实覆盖了安全方面的负向场景、权限限制和并发路径。比如超级管理员标志分别为 `1`、`0` 和 `null` 时的行为。

主脑按 `file:line` 回到源码或文档逐条核实。`频次 × 严重度 ≥ 5` 的确认缺陷必须返修，修完后自动开始下一轮全新的隔离盲审。直到有一轮核实出 `0` 条得分 `≥ 5` 的确认缺陷才放行。这道关口最多 3 轮。

### 第 3 步 · 按风险跑验证并查明失败原因

按风险档位运行下面适用的验证。T1 可以只做轻量验证。

- T1～T3 用 TDD。按改动测试核心金额公式、非法状态跳转、越权操作和并发 CAS 条件更新，以及超时重试时是否沿用原编号。每个被拦下的高分缺陷都要补回归单测，并永久保留。
- T2 的重点场景和 T3 的核心场景用 BDD。在 `docs/70-验收与验证资产/bdd/` 维护并运行 Gherkin `.feature`。页面流程用 Playwright，捕获 `console.error` 和 `pageerror`。后端跨仓流程用 Python 或 `apifox` 调接口。
- T3 涉及多步状态变化或资金守恒时，用 `Hypothesis`。在 `docs/70-验收与验证资产/stateful/` 用 `pytest` 跑状态机属性测试，检查操作顺序随机打乱后，金额和状态是否仍满足必须成立的条件。
- T3 遇到极端的跨语言并发写入，同时涉及不可逆的资金操作或外部副作用时，用 `Quint` 和不变量 SQL。在 `docs/70-验收与验证资产/formal/` 核验 `.qnt` 模型。Windows PowerShell 中使用 `quint.cmd run` 和 `quint.cmd verify`，正例和反例都要核验。还要把运行时必须成立的条件写成只读 SQL，放到 `tools/assurance-invariants/catalog/`。

任何测试失败都必须先查清属于下面五类中的哪一类。不能为了通过测试而放松断言或改变业务规则。

1. 代码问题。修复导致问题的代码，并留下回归测试。
2. 规格有误。回查 PRD 和技术设计，确认有误后同步更新 `R-*`。不能擅自改代码或删断言来让测试通过。
3. 测试写法问题。修正测试准备或断言写法，再跑一遍验证。
4. 环境问题。记录实际环境或配置缺了什么，说明它会卡住哪一步，或将它列为仍未解决的风险。
5. 脏数据问题。清理隔离的测试数据，再核对操作涉及哪些数据，不能污染共享环境。

### 第 4 步 · 更新交付文档

- 在 `docs/60-评审与验证记录/20-核对与验收/` 更新提测交接单。直接引用 `docs/70` 的可执行场景及测试命令和结果，省去重复抄写。
- 部署清单按模板的五部分填写。把 SQL 写进正文，注明任务的配置位置和配置值。模板见 部署Checklist通用模板（工作区 `docs/50-工程规范与操作/30-模板/部署Checklist通用模板.md`）。
- 在 `docs/60-评审与验证记录/changes/<change-id>.md` 更新串联单里的 `head` SHA、各轮盲审结果和未解决风险的门禁标签 `卡代码合并`、`卡生产放量`。

### 第 5 步 · 更新知识库和验证资产

这一步可以手动触发，也会在合入 `master` 后触发。

- 手动触发。在开发或验收阶段，由人或 Agent 主动发起。
- 合并触发。功能分支按 `git merge --no-ff` 合入远端 `master`，读回确认后必须做下面的核对。

触发后要完成四件事。

1. 只根据最终代码和已经在环境中证实的结果，更新 `docs/30-事实基线与研究/10-事实基线/` 下唯一的事实正文。标明哪些结论属于 `code-backed`、`env-verified` 或 `runtime-observed`。事实正文不能反过来引用串联单。见 文档治理与归一规则第10节（工作区 `docs/90-文档治理/10-规则与台账/文档治理与归一规则.md` 第 10 节）。
2. 必须运行下面的脚本，确认 `docs/20-项目与系统导航/业务域/` 下只有一处主归属指向这份正文，`事实基线总表.md` 也有它的链接。检查没有正文漏挂、重复主归属、断链或事实正文反向引用串联单。

   ```powershell
   python tools/engineering-change/check_kb_sync.py
   ```
3. 把新增的回归单测、`.feature`、`Hypothesis`、`Quint` 模型和 `assurance-invariants` SQL 的路径，登记到对应事实正文的证据区。
4. 如果发现其他变更也可能遇到的问题，写成一行红线，同步到对应的专项文档和红线索引。见 编码规避原则（工作区 `docs/50-工程规范与操作/10-规范/编码规避原则总览.md`） 和 [redline-index.md](../engineering-change/references/redline-index.md)。
