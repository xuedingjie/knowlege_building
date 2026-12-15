---
id: acme-impact-triggers
layer: L2
kind: impact
title: AcmeShop 变更反向影响触发器矩阵（TRG-01..04）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [触发器, TRG-01, TRG-02, TRG-03, TRG-04, 爆炸半径, 反向影响]
evidence: code_verified
updated: 2026-01-15
---

# AcmeShop 变更反向影响触发器矩阵（TRG-01..04）

只要新需求或缺陷修复命中以下任一触发器，必须在技术方案定稿前完成对应的反向影响面核查。

| 触发器 | 触发条件（改了什么） | 影响核心表 / 锁 | 必读卡片与动作 |
| --- | --- | --- | --- |
| `TRG-01` | 订单状态流转、部分退款金额校验、自动关单扫描条件 | `orders`、`refund_record` | 读 [订单部分退款单轨](../03-chains/track-order-refund.md) + [客户端契约](client-contracts.md) + 跑 `impact --table orders` |
| `TRG-02` | 钱包余额增减、返现扣减、锁 Key 或锁协议变更 | `wallet_account`、`wallet_balance_lock_` | 读 [共享资源与锁](shared-resources-locks.md) + [雷区明细](landmines/commerce-mines.md) + 跑 `impact --lock wallet_balance_lock_` |
| `TRG-03` | 优惠券状态、退券有效期、过期或返现定时任务 | `user_coupon`、`wallet_account` | 读 [退券单轨](../03-chains/track-coupon-wallet.md) + [多仓任务矩阵](dual-repo-crons-scanners.md) + [E1 活度卡](e1-runtime-card.md) |
| `TRG-04` | Feign 超时/重试、退款幂等键、风控拦截规则或回调配置 | `orders`、`refund_record` | 读 [鉴权签名与幂等](auth-crypto-callbacks-config.md) + [动态开关](switches-config-matrix.md) + [已知盲区](known-gaps.md) |
