---
id: acme-playbook-prd-probes
layer: L3
kind: playbook
title: AcmeShop PRD 盲区探针清单（PRD-01..PRD-05）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [PRD探针, 盲区, PRD-01, PRD-05, 部分退款, 退券, 余额不足, 并发, 风控]
evidence: policy
updated: 2026-01-15
---

# AcmeShop PRD 盲区探针清单（`PRD-01`..`PRD-05`）

评审涉及退款、钱包或优惠券的新 PRD 时，逐条追问以下盲区：

### PRD-01 · 多次部分退款累计守恒与关单边界（`TRG-01`、`TRG-02`）
- 连续发起多次部分退款时，累计 `refunded_amount` 上限如何校验？最后一次退完后订单是否自动切 `CLOSED(40)`？

### PRD-02 · 退券与钱包扣回失败的原子口径（`TRG-02`、`TRG-03`）
- 当用户已花掉返现导致 `wallet_account.balance < rebate` 时，部分退款是**直接拒绝**、**从本次退款金额中抵扣**，还是**记欠款挂账**？

### PRD-03 · 退还优惠券的有效期顺延口径（`TRG-03`）
- 原券若已过 `expire_at`，退回后是否顺延 N 天？否则次日 `00:05` `expire_coupons_job` 会立即将其置为 `EXPIRED(4)`。

### PRD-04 · 弱网重试与并发幂等体验（`TRG-01`、`TRG-04`）
- 用户弱网连点或 Feign 超时重试时，如何保证只退一笔钱、只退一张券？超时未知态页面如何展示？

### PRD-05 · 生产风控网关前置拦截与拒绝文案（`TRG-04`）
- 拆分多笔部分退款是否会触发未克隆服务 `risk-gateway-prod` 的频次风控？拒绝时前端文案与申诉入口如何展示？
