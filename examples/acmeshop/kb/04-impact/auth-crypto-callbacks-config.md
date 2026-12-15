---
id: acme-impact-auth-callbacks
layer: L2
kind: impact
title: 鉴权、签名与跨服务幂等边界
domains: [orders, payments-wallet]
triggers: [TRG-01, TRG-02, TRG-04]
tables: [orders, wallet_account, refund_record]
locks: [wallet_balance_lock_]
repos: []
keywords: [鉴权, 签名, 幂等, Feign, risk-gateway-prod, 重试, 安全负测]
evidence: code_verified
updated: 2026-01-15
---

# 鉴权、签名与跨服务幂等边界

## 1. 边界清单

1. **内部 Feign 路由保护**：`POST /billing/refund` 为内网记账接口，不得暴露至公网网关；调用方须附带服务间签名头并校验调用来源（`TRG-04`）。
2. **退款幂等唯一键缺失（`LM-COM-02`）**：当前 `BillingFeignClient.BillingRefundPayload` 仅传 `(orderId, userId, amountCents)`，未传 `refundRequestId`，且 `refund_record` 无幂等唯一索引。新增或改造退款接口前，必须补齐 `UNIQUE(refund_request_id)`（`TRG-01`、`TRG-04`）。
3. **风控网关超时策略（`risk-gateway-prod`）**：外部风控调用必须设置显式连接/读取超时，并与业务方明确**fail-closed（拒绝）**或**fail-open（放行并人工复核）**口径，禁止隐式无限阻塞导致锁超时（`TRG-02`、`TRG-04`）。

## 2. 必覆安全与负向测试

- 相同 `refundRequestId` 并发重放 2 次，断言 `wallet_account.balance` 仅入账 1 次且 `refund_record` 仅落 1 条。
- 跨用户越权请求（Token 所属 `userId` ≠ 订单 `orders.user_id`），断言 `POST /order/refund` 返回 403 且无任何表写入。
