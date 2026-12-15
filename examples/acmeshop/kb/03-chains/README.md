---
id: acme-chains-index
layer: L2
kind: chain
title: AcmeShop 单轨业务链路索引
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [单轨链路, 索引, 退款链路, 退券链路, 钱包入账]
evidence: code_verified
updated: 2026-01-15
---

# AcmeShop 单轨业务链路索引

本目录沉淀 AcmeShop 跨语言核心主链路，每条链路均给出“入口 → 写表/锁/RPC → 删一步会炸什么”的硬约束清单。

| 链路编号 | 卡片入口 | 跨越仓库 | 关联触发器 | 核心共享表 / 锁 |
| --- | --- | --- | --- | --- |
| `CHAIN-01` | [订单部分退款与钱包入账单轨](track-order-refund.md) | `acme-order-java` → `acme-billing-go` (+ `risk-gateway-prod`) | `TRG-01`、`TRG-02`、`TRG-04` | `orders`、`wallet_account`、`refund_record`、`wallet_balance_lock_` |
| `CHAIN-02` | [退券与返现回滚单轨](track-coupon-wallet.md) | `acme-promo-py` ↔ `acme-billing-go` / `acme-order-java` | `TRG-02`、`TRG-03` | `user_coupon`、`wallet_account` |
