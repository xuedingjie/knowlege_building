---
id: requirement-exploration
layer: L3
kind: playbook
title: 新需求 5 步渐进探索 SOP 与 6 段式对齐卡模板
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [需求探索, SOP, Step 0, Step 4, 对齐卡, prd-check, 渐进披露, 排雷]
evidence: policy
updated: 2026-01-01
---

# 新需求 5 步渐进探索 SOP 与 6 段式对齐卡模板

> **适用时机**：拿到一句话业务想法、PRD 草案、重构提议或紧急线上变更单时，在写一行设计或代码之前，花 3–10 分钟跑完以下 5 步，即可筛出绝大多数跨仓盲区与雷区。

## 1. 通用 5 步渐进探索 SOP（`Step 0 .. Step 4`）

### Step 0 · 机器首筛（30 秒）
运行 ProofKB 入口命令，让引擎从卡片 + ProofCore SQLite 中产出初筛信号：
```bash
python engine/kb.py --config kb.config.json prd-check "<一句话需求或 PRD 摘要>"
```
记录命中的 4 类锚点：**触发器（`TRG-XX`）**、**候选域/链卡片**、**现存雷区（`LIVE-BUG`/`LATENT-TRAP`）** 与 **已知盲区（`known_gap`）**。

### Step 1 · L1 术语消歧与业务域定界（1–2 分钟）
- 先扫 [术语消歧字典](../01-glossary/README.md)，排除同名字段反转（如否定开关、`0/1` 反转）或概念混淆（如把"受理"当"入账"、把"前端隐藏"当"后端禁用"）。
- 打开命中的 `02-domains/*.md`（如 [核心业务域](../02-domains/core-domain.md)、[平台与运行态域](../02-domains/platform-runtime.md)），锁定涉及的权威主表、关键不变量与非本域边界。

### Step 2 · L2 单轨链路与反向影响面下钻（2–4 分钟）
- 若改动涉及核心主单生命周期或复用旧链路，精读 `03-chains/` 对应单轨卡（见 [单轨索引](../03-chains/README.md)），重点查「轨道谓词、反向过滤、删步破坏清单」。
- 按命中的表/锁/接口/枚举执行反向爆炸半径查询，并精读对应的 `04-impact/` 卡片：
  - `kb.py --config kb.config.json impact --table <表名>`（核查全部跨仓旁路写手与扫表 SQL）
  - `kb.py --config kb.config.json impact --lock <锁前缀>`（核查跨语言锁类型与 `WRONGTYPE`）
  - `kb.py --config kb.config.json impact --enum <枚举名>`（核查跨服务枚举值与老端兼容）

### Step 3 · L3 E1 生产活度分诊与防漏自检（2–3 分钟）
- 对照 [E1 生产预检卡](../04-impact/e1-runtime-card.md) 区分 `E1 RUNNING`（实弹，必防）与 `E1 STOPPED`（休眠死口子，不瞎改也不误启）。
- 逐条过一遍命中的 [PRD 8 大盲区探针](prd-blindspot-probes.md) 与 [技设 8 大必覆清单](tech-design-mustcovers.md)，标记待产品拍板的歧义项与待开工前补证的 `known_gap`。

### Step 4 · 源码抽检复核与输出 6 段式对齐卡
- 对关键写手、锁、回调或开关，按 `repo:file:line` 抽检最新主分支源码复核（绝不盲信二手转述）。
- 将结论沉淀为下方「6 段式需求影响对齐卡」，与产品/测试/关联仓 Owner 对齐后再进入详细设计与编码。

---

## 2. 可复制模板：6 段式需求影响对齐卡

```markdown
## 需求影响与防漏对齐卡：<需求名称>

### 1. 需求口径与术语消歧
- 核心业务目标与新老切分边界（`cutoverDate` / 灰度对象 / 存量单处置）：
- 已排除的歧义词/字段反转（引用 glossary 实证）：

### 2. 命中触发器与业务域 / 单轨链路
- 命中触发器：`TRG-XX`（写清触发原因）
- 涉及域与单轨链路：`02-domains/...`、`03-chains/...`
- 复用旧链路的反向过滤与删步影响：

### 3. 跨仓爆炸半径（E2 源码 + ProofCore 实证）
- 共享表与全部写手（主写 / 旁路 / 定时扫描）：
- 分布式锁与并发守卫（含跨语言协议 / DB UK / CAS）：
- 客户端兼容契约（老版本 App / H5 / 外部回调）：

### 4. E1 生产活度分诊与雷区处置
- 命中 `E1 RUNNING` 实弹与需重点防护路径：
- 命中 `E1 STOPPED` / 休眠口子（显式声明不动/不误启）：
- 命中历史雷区（`LIVE-BUG` 须同步止血；`LATENT-TRAP` 须满足防爆前置条件）：

### 5. 待产品拍板盲区与 `known_gap` 补证门禁
- 待确认 PRD 盲区（对应 `PRD-01..08`）：
- 显式 `known_gap`（未克隆仓 / 能力缺失 / 待补 E1 证据）及责任人：

### 6. 技术方案与验收必覆红线
- 必须覆盖的 `TD-01..08` 清单、安全/权限/租户负向测试、灰度开关与非对称回滚预案：
```
