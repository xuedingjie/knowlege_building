---
id: acme-playbook-redline-router
layer: L3
kind: playbook
title: AcmeShop 工程红线路由表
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [工程红线, 路由表, TRG-01, TRG-02, TRG-03, TRG-04, 防御检查]
evidence: policy
updated: 2026-01-15
---

# AcmeShop 工程红线路由表

| 命中触发器 | 必守核心工程红线 | 对应检查卡片 |
| --- | --- | --- |
| `TRG-01` | 订单状态机单向推进；自动关单仅扫 `PENDING(10)`；部分退款累计金额不超过实付总额 | [订单部分退款单轨](../03-chains/track-order-refund.md)、[客户端契约](../04-impact/client-contracts.md) |
| `TRG-02` | 严禁 Redisson Hash 与 Redis String 共用 `wallet_balance_lock_`；收口 `wallet_account` 三语言直写；扣减必带 `balance >= ?` | [共享资源与锁](../04-impact/shared-resources-locks.md)、[雷区明细](../04-impact/landmines/commerce-mines.md) |
| `TRG-03` | 退券必须明确 `expire_at` 顺延口径；区分 `[E1 RUNNING]` `expire_coupons_job` 与 `[E1 STOPPED]` `legacy_cashback_job` | [多仓定时任务矩阵](../04-impact/dual-repo-crons-scanners.md)、[E1 生产活度卡](../04-impact/e1-runtime-card.md) |
| `TRG-04` | 跨服务退款必带 `refundRequestId` 幂等键；开启 Feign 重试前先修 `LM-COM-02`；改退款前必核 `risk-gateway-prod` | [鉴权签名与幂等](../04-impact/auth-crypto-callbacks-config.md)、[已知盲区](../04-impact/known-gaps.md) |
