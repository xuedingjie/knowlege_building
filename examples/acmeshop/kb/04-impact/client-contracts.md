---
id: acme-impact-client-contracts
layer: L2
kind: impact
title: 客户端与跨服务接口契约
domains: [orders, payments-wallet]
triggers: [TRG-01, TRG-02, TRG-04]
tables: [orders, refund_record]
locks: []
repos: []
keywords: [接口契约, /order/refund, /billing/refund, BillingFeignClient, 金额单位, 分, 兼容]
evidence: code_verified
updated: 2026-01-15
---

# 客户端与跨服务接口契约

## 1. 对外与跨服务 HTTP 契约

| 接口路径 | 提供方 | 调用方 | 关键字段与约束 |
| --- | --- | --- | --- |
| `POST /order/refund` | `acme-order-java` (`OrderRefundController.java`) | App / Web / 客服后台 | `orderId` (long)、`userId` (string)、`refundAmountCents` (整数分)、`rebateDeductionCents` (整数分)；返回 `code` (`OK` / `LOCK_BUSY`) |
| `POST /billing/refund` | `acme-billing-go` (`handler.go`) | `acme-order-java` (`BillingFeignClient.java`) | `orderId` (int64)、`userId` (string)、`amountCents` (整数分)；返回 `status` (`RefundSuccess=2` / `RefundFailed=3`) |

## 2. 向后兼容红线

1. **金额单位锁定为整数分（cents）**：所有字段名以 `*Cents` 显式标注，禁止改成浮点元或更改字段类型，避免旧版客户端反序列化失败（`TRG-02`）。
2. **新增幂等键必须向后兼容**：向 `POST /billing/refund` 增补 `refundRequestId` 时，须先在 `acme-billing-go` 兼容旧版请求平滑上线，再切换 `acme-order-java` 强制传递（`TRG-04`）。
3. **状态码只增不改**：`OrderStatusEnum` (`10/20/30/40`) 与 `RefundStatus` (`1/2/3`) 禁止复用意涵或删改旧值（`TRG-01`）。
