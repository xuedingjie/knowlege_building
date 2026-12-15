---
id: acme-chain-order-refund
layer: L2
kind: chain
title: 订单部分退款与钱包入账单轨（CHAIN-01）
domains: [orders, payments-wallet]
triggers: [TRG-01, TRG-02, TRG-04]
tables: [orders, wallet_account, refund_record]
locks: [wallet_balance_lock_]
repos: []
keywords: [部分退款, OrderRefundController, OrderRefundService, BillingFeignClient, HandleRefund, ProcessRefund, WRONGTYPE]
evidence: code_verified
updated: 2026-01-15
---

# 订单部分退款与钱包入账单轨（CHAIN-01）

## 1. 轨道判定与调用拓扑

```text
POST /order/refund (acme-order-java: OrderRefundController)
  └─> [生产前置网关] risk-gateway-prod (uncloned_known_gap)
  └─> OrderRefundService.processPartialRefund()
        1. Redisson Hash Lock: wallet_balance_lock_<userId>
        2. UPDATE orders SET status=30, refunded_amount=refunded_amount+?
        3. UPDATE wallet_account SET balance=balance-? (返现扣减)
        4. Feign POST /billing/refund -> acme-billing-go (handler.go: HandleRefund)
             4a. Go Redis SetNX String Lock: wallet_balance_lock_<userID>  <-- WRONGTYPE!
             4b. UPDATE wallet_account SET balance=balance+?
             4c. INSERT INTO refund_record (...)
```

## 2. 跨仓写手与锁清单

| 步骤 | 仓库 / 文件 | 写表或锁资源 | 协议 / 风险 |
| --- | --- | --- | --- |
| 1 | `acme-order-java` (`OrderRefundService.java`) | `wallet_balance_lock_` | `redisson_hash`（与 Go 冲突，`LM-COM-01`） |
| 2 | `acme-order-java` (`OrderRefundService.java`) | `orders`、`wallet_account` | 持锁期间执行同步 Feign |
| 3 | `acme-billing-go` (`refund_service.go`) | `wallet_balance_lock_` | `redis_string_setnx`（`WRONGTYPE` 冲突） |
| 4 | `acme-billing-go` (`refund_service.go`) | `wallet_account`、`refund_record` | 缺幂等键，重试重复入账（`LM-COM-02`） |

## 3. “删一步会炸什么”清单

- **若跳过 `risk-gateway-prod` 核对**：生产高额退款风控拦截策略可能直接拒绝或触发异常告警（`TRG-04`）。
- **若只改 Java 锁不改 Go 锁**：Redis 同前缀 Key 仍会发生 `WRONGTYPE` 报错，退款接口间歇性 500（`TRG-02`）。
- **若在 `OrderRefundService` 中直接开启 Feign 重试而未加 `refundRequestId`**：Go 侧重复执行 `UPDATE wallet_account` + `INSERT INTO refund_record`，引发资损（`TRG-01`、`TRG-04`）。

## 4. 关联卡片

- [共享资源与锁](../04-impact/shared-resources-locks.md) · [电商域雷区](../04-impact/landmines/commerce-mines.md) · [已知盲区](../04-impact/known-gaps.md)
