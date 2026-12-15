---
id: track-example
layer: L2
kind: chain
title: 示例单轨链路卡（主单履约与逆向退款模板）
domains: [core-domain]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [单轨链路, 轨道谓词, 反向过滤, 五层终态, 删步破坏, 写手, 分布式锁]
evidence: policy
updated: 2026-01-01
---

# 示例单轨链路卡（主单履约与逆向退款模板）

> **模板说明**：复制本文件并命名为 `track-<business-flow>.md`（例如 `track-standard-checkout.md`、`track-subscription-billing.md`），用真实 `origin/master` 源码位置替换占位符，并在 [单轨链路索引](README.md) 与 [INDEX.md](../INDEX.md) 中登记。

## 1. 轨道谓词与反向过滤守卫（Track Predicate & Reverse-Filter Guard）

当多条业务轨道共用 `orders` / `ledger_account` 等主表时，**既要写清"如何识别本轨"，更要写清"哪些存量扫描器/查询必须排除本轨"**：

| 维度 | 规则定义（替换为真实字段与源码位置） | 漏配后果 |
| --- | --- | --- |
| 正向轨道谓词 | `orders.biz_type = <TARGET_TYPE>` 且 `orders.created_at >= <cutover_date>` | 新老单混算、切流前后历史单状态错乱 |
| 老定时任务反向过滤 | 存量超时关单 Job、自动结算 Job 必须显式加 `AND biz_type != <TARGET_TYPE>`（见 [多仓任务竞争](../04-impact/dual-repo-crons-scanners.md)） | 老 Job 误关新轨订单或重复触发扣款 |
| 列表/报表/导出过滤 | C 端列表、运营导出、财务对账按轨道显式分流或隔离展示 | 隐藏态或未完结数据泄漏至客户端或错账 |

## 2. 端到端五层终态边界（5-Layer Completion Boundary）

每个核心阶段必须同时核对 5 层状态，禁止凭单层状态推断全链路已完成（`TRG-01` / `TRG-02`）：

| 阶段 | 主单状态（Order） | 支付状态（Pay） | 履约状态（Fulfill） | 逆向/退款状态（Refund） | 对外可见性（Client View） | 入口与证据（替换 `repo:file:line`） |
| --- | --- | --- | --- | --- | --- | --- |
| 1. 下单受理 | `CREATED` | `UNPAID` | `INIT` | `NONE` | 展示待支付 | `<order-service>:OrderCreateService` |
| 2. 支付回调入账 | `PAID` | `PAID_SUCCESS` | `PENDING` | `NONE` | 展示待履约 | `<billing-service>:PayCallbackHandler` |
| 3. 履约交付完成 | `COMPLETED` | `PAID_SUCCESS` | `DELIVERED` | `NONE` | 展示已完成 | `<fulfill-service>:DeliveryFinishService` |
| 4. 逆向退款受理 | `REFUNDING` | `PARTIAL_OR_FULL` | `CANCELLED` | `PROCESSING` | 展示退款中 | `<billing-service>:RefundApplyService` |
| 5. 退款回执完结 | `CLOSED` | `REFUNDED` | `CLOSED` | `SUCCESS` | 展示已退款关闭 | `<billing-service>:RefundCallbackHandler` |

> **关键守卫**：支付通道返回同步 `ACK` 仅代表 `PROCESSING`，**不等于** `PAID_SUCCESS`；若异步回调超时未达（`UNKNOWN`），必须走主动查单 Job 收敛，禁止直接回滚订单（`TRG-02` / `TRG-04`）。

## 3. 删步破坏清单（Step-Deletion Breakage List）

> **用途**：当产品提出"这个新场景复用旧主流程，但跳过第 X 步（如免预审、免冻结、直接发单）"时，立刻对照此表核查隐式前置依赖！

| 若跳过 / 旁路该步骤 | 缺失的隐式副作用 / 字段 | 下游必炸点（替换为真实源码证据） | 必须同步改造项 |
| --- | --- | --- | --- |
| 跳过步骤 1 的幂等预占位 | 未生成 `biz_request_no` 唯一记录 | 重试请求并发创建多张重复主单 | 上游补唯一请求号与 DB 唯一索引（`TRG-03`） |
| 跳过步骤 2 的账本冻结/记账 | `ledger_account` 无对应冻结流水 | 步骤 4 退款扣减余额时负余额或对账不平 | 退款分支增加轨道校验，走独立无冻结记账路径（`TRG-02`） |
| 跳过步骤 3 的履约事件发布 | 未写入履约完成时间戳 `delivered_at` | 下游 T+1 结算 Job 因 `delivered_at IS NULL` 永久挂死 | 明确无履约场景的结算触发基准字段（`TRG-01` / `TRG-03`） |
| 跳过步骤 5 的终态广播 | 未通知通知中心/外部 Webhook | 订单已退款但仍持续触发续费/催收短信通知 | 在退款完结态显式关停所有关联下游通知任务（`TRG-04`） |

## 4. 本轨共享写手、锁与回调边界

- **共享写手**：汇总所有更新 `orders` 与 `ledger_account` 的同步接口、异步回调、定时任务，与 [共享资源与锁注册表](../04-impact/shared-resources-locks.md) 保持 1:1 对应。
- **锁与幂等**：所有状态推进同时要求「分布式锁（同协议 Key）+ DB 条件更新（`WHERE id=? AND status=?`）+ 唯一业务幂等键」，防止锁过期或双活回调穿透（`TRG-03`）。
- **外部回调与对账**：回调验签、幂等落库与对账兜底参见 [鉴权回调与加密边界](../04-impact/auth-crypto-callbacks-config.md) 及 [核心域雷区](../04-impact/landmines/core-mines.md)。
