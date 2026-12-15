---
id: acme-domain-orders
layer: L1
kind: domain
title: 订单与逆向退款域（orders）
domains: [orders]
triggers: [TRG-01, TRG-02, TRG-04]
tables: [orders, wallet_account, refund_record]
locks: [wallet_balance_lock_]
repos: []
keywords: [订单域, OrderRefundController, OrderRefundService, OrderAutoCancelJob, BillingFeignClient, orders]
evidence: code_verified
updated: 2026-01-15
---

# 订单与逆向退款域（orders）

## 1. 域职责与核心边界

- **核心服务**：`acme-order-java`（Spring Boot + MyBatis-Plus + Redisson + OpenFeign + XXL-JOB）。
- **核心入口**：
  - HTTP：`POST /order/refund`（`OrderRefundController.java`）受理部分退款请求。
  - Cron：`@XxlJob("OrderAutoCancelJob")`（`OrderAutoCancelJob.java`，`[E1 RUNNING]`）关闭超时未支付订单。
  - Outbound RPC：`BillingFeignClient.java`（`@FeignClient(name = "acme-billing-go")`）调用 `POST /billing/refund`。
- **核心主表**：`orders`（权威写手为 `acme-order-java`），并跨界直写 `wallet_account` 扣减返现。

## 2. 触发器与必读下钻卡片

| 触发器 | 本域高风险变更场景 | 必读 L2/L3 卡片 |
| --- | --- | --- |
| `TRG-01` | 修改订单状态机、部分退款金额校验、未支付自动关单条件 | [订单部分退款单轨](../03-chains/track-order-refund.md)、[术语消歧](../01-glossary/README.md) |
| `TRG-02` | 改动退款前返现扣减、钱包加锁粒度或与 Go 账务服务的锁协同 | [共享资源与锁](../04-impact/shared-resources-locks.md)、[交易域雷区](../04-impact/landmines/commerce-mines.md) |
| `TRG-04` | 调整 Feign 超时/重试、退款幂等键或对接未克隆生产风控网关 | [鉴权签名与幂等](../04-impact/auth-crypto-callbacks-config.md)、[已知盲区](../04-impact/known-gaps.md) |

## 3. 本域不变量与高危红线

1. **禁止跨越状态流转**：`OrderAutoCancelJob` 仅允许关闭 `status = PENDING(10)` 的超时订单，严禁扫描或误关 `PAID(20)` / `PARTIAL_REFUNDED(30)` 订单（`TRG-01`）。
2. **禁止在持锁期间无限重试外部 RPC**：`OrderRefundService` 当前持有 Redisson 锁 `wallet_balance_lock_<userId>` 同时同步调用 `acme-billing-go`，而 Go 侧使用 Redis String `SetNX` 抢同一 Key，直接触发 `WRONGTYPE`（`TRG-02`，见 `LM-COM-01`）。
3. **跨服务调用必须带幂等键**：`BillingFeignClient` 当前请求体缺少 `refundRequestId`，超时重试会重复入账（`TRG-04`，见 `LM-COM-02`）。
