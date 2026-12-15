---
id: domain-core
layer: L1
kind: domain
title: 核心业务域路由卡（示例模板）
domains: [core-domain]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [核心业务域, 订单, 状态机, 账务, 退款, 回调, 并发, 客户端兼容]
evidence: policy
updated: 2026-01-01
---

# 核心业务域路由卡（示例模板）

> **模板说明**：按本司真实业务边界复制并拆分为 3–8 张独立域卡（例如交易履约域、资金支付域、会员营销域、商户供给域等），并同步在 `kb.config.json` 的 `domains` 中注册。
> **校验硬约束**：本卡 Frontmatter 的 `triggers` 集合必须与正文中出现的 `TRG-XX` 严格一致。

## 1. 域职责与核心边界

- **核心职责**：承载主单据全生命周期（下单/受理、履约/交付、变更/取消、退款/逆向）、核心资金账务记账与对账，以及对内/对外业务契约暴露。
- **权威主表（示例，替换为真实表清单）**：`orders`（主单与主状态）、`ledger_account`（账户余额与资金流水）。
- **核心仓库（基线化后在 Frontmatter `repos` 绑定 `repo@<12位SHA>`）**：主业务服务仓、账务服务仓、聚合网关/BFF 仓、前端端侧仓。
- **显式非本域职责**：通用鉴权框架、底层配置中心刷新机制、多租户基础设施路由由 [平台与运行态域](platform-runtime.md) 承载。

## 2. 高风险触发器与下钻路由

| 触发器 | 在本域中的典型改动场景 | 必读 L2/L3 卡片 |
| --- | --- | --- |
| `TRG-01` | 新增/修改主单状态、枚举值、列表可见性、搜索过滤或端侧隐藏规则 | [示例单轨链路](../03-chains/track-example.md)、[术语消歧字典](../01-glossary/README.md) |
| `TRG-02` | 余额增减、支付记账、部分/全额退款、手续费分摊、尾差处理与对账口径 | [PRD 盲区探针](../05-playbooks/prd-blindspot-probes.md)、[核心域雷区](../04-impact/landmines/core-mines.md) |
| `TRG-03` | 多仓同写 `orders` / `ledger_account`、加锁粒度变化、定时扫表与 MQ 消费竞态 | [共享资源与锁注册表](../04-impact/shared-resources-locks.md)、[多仓任务竞争矩阵](../04-impact/dual-repo-crons-scanners.md) |
| `TRG-04` | 新增/调整支付或第三方外部通道调用、异步 Webhook 回调状态推进与超时查单 | [鉴权回调与加密边界](../04-impact/auth-crypto-callbacks-config.md)、[变更触发器矩阵](../04-impact/change-triggers.md) |
| `TRG-05` | 调整面向 App / H5 / 小程序或开放 API 的字段类型、枚举映射、金额单位或错误码 | [老客户端兼容契约](../04-impact/client-contracts.md) |

## 3. 核心表与写手分布（初始化后由 ProofCore 填充）

执行 `kb.py --config kb.config.json impact --table orders` 后，将跨仓多写手摘要沉淀至此表（只录关键写入口，明细留在 ProofCore SQLite）：

| 表名 | 主写服务（权威入口） | 旁路写手（需重点防并发/漏状态） | 并发守卫方式（锁 / CAS / 唯一键） |
| --- | --- | --- | --- |
| `orders` | `<order-service>`（替换） | `<async-worker>`、`<admin-ops>`（替换） | 状态机 CAS + 分布式锁（见 [共享资源与锁](../04-impact/shared-resources-locks.md)） |
| `ledger_account` | `<billing-service>`（替换） | `<reconcile-job>`（替换） | 幂等流水号 UK + 行锁 / 乐观锁 |

## 4. 关键不变量（Invariants）

1. **五层状态不混用**：主单状态、支付状态、履约状态、逆向退款状态、对外展示状态分离维护，严禁拿某一层状态直接推导另一层终态（`TRG-01`）。
2. **资金守恒与尾差闭环**：每笔支付/退款/分账明细之和必须严格等于主单金额，整除尾差归属（首期/末期/平台吸收）必须显式落盘，禁止在多个服务各自重算（`TRG-02`）。
3. **事务与外部 RPC 隔离**：严禁在数据库长事务内同步调用第三方接口或发不可回滚外部扣款；外部回调与定时任务必须可重入幂等（`TRG-03`、`TRG-04`）。
4. **存量老端向后兼容**：老客户端无法强制瞬时升级，新增枚举/字段变更必须保证旧端反序列化不崩且语义可降级（`TRG-05`）。

## 5. 开工前必查清单

- 需求涉及状态流转或复用旧链路时，先读 [示例单轨链路](../03-chains/track-example.md) 确认"轨道谓词 + 反向过滤 + 删步破坏清单"。
- 涉及现网定时任务或并发开关时，必读 [E1 生产预检卡](../04-impact/e1-runtime-card.md) 确认生产活度（`RUNNING` vs `STOPPED`）。
- 涉及历史高危模块时，必查 [核心域雷区明细](../04-impact/landmines/core-mines.md) 与 [已知盲区注册表](../04-impact/known-gaps.md)。
