---
id: acme-domain-payments-wallet
layer: L1
kind: domain
title: 钱包账务与资金结算域（payments-wallet）
domains: [payments-wallet]
triggers: [TRG-01, TRG-02, TRG-04]
tables: [wallet_account, refund_record, orders]
locks: [wallet_balance_lock_]
repos: []
keywords: [钱包, 账务, 结算, acme-billing-go, wallet_account, refund_record, WRONGTYPE, SetNX]
evidence: code_verified
updated: 2026-01-15
---

# 钱包账务与资金结算域（payments-wallet）

## 1. 域职责与核心边界

- **核心服务**：`acme-billing-go`（Go + Gin + `go-redis/v9` + SQL）。
- **核心入口**：`POST /billing/refund`（`internal/billing/handler.go`），承接 `acme-order-java` Feign 请求。
- **核心数据表**：
  - `wallet_account`：用户钱包余额表（**三语言共享直写表**，Java / Go / Python 均有 `UPDATE`）。
  - `refund_record`：退款执行审计流水表（仅 `acme-billing-go` 写入）。

## 2. 触发器与必读下钻卡片

| 触发器 | 本域高风险变更场景 | 必读 L2/L3 卡片 |
| --- | --- | --- |
| `TRG-01` | 退款金额与订单已退金额对账、`refund_record.status` 枚举变更 | [订单部分退款单轨](../03-chains/track-order-refund.md)、[客户端契约](../04-impact/client-contracts.md) |
| `TRG-02` | 钱包余额增减、并发锁协议整改、三语言多写手收口 | [共享资源与锁](../04-impact/shared-resources-locks.md)、[交易域雷区](../04-impact/landmines/commerce-mines.md) |
| `TRG-04` | 退款请求防重幂等、外部风控网关前置放行与超时策略 | [鉴权签名与幂等](../04-impact/auth-crypto-callbacks-config.md)、[已知盲区](../04-impact/known-gaps.md) |

## 3. 本域不变量与高危红线

1. **锁协议必须跨语言对齐**：Go 侧 `SetNX("wallet_balance_lock_" + userID)` 创建 String Key，与 Java Redisson `getLock` 的 Hash Key 在 Redis 中发生 `WRONGTYPE` 冲突，必须统一为单写手服务或同协议 Lua 锁（`TRG-02`）。
2. **资金入账与流水必须同事务+幂等**：`UPDATE wallet_account` 与 `INSERT INTO refund_record` 必须绑定唯一 `refund_request_id` 并在同一数据库事务内提交，防止半成功与重试双记账（`TRG-01`、`TRG-04`）。
3. **金额不可为负**：扣减返现或余额调整必须带 `WHERE user_id = ? AND balance >= ?` 条件保护，严禁裸扣减产生负余额（`TRG-02`）。
