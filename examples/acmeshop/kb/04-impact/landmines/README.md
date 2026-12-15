---
id: acme-landmines-index
layer: L3
kind: landmine
title: AcmeShop 历史雷区总索引（LIVE-BUG / LATENT-TRAP）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [雷区, LIVE-BUG, LATENT-TRAP, LM-COM-01, LM-COM-02, LM-COM-03, LM-COM-04, WRONGTYPE]
evidence: code_verified
updated: 2026-01-15
---

# AcmeShop 历史雷区总索引（LIVE-BUG / LATENT-TRAP）

本索引登记全部已核实的历史缺陷与潜伏架构陷阱，明细均位于 [交易、钱包与促销雷区明细](commerce-mines.md)。

| 雷区 ID | 分级 | 类型 | 触发器 | 一句话摘要 | 明细入口 |
| --- | --- | --- | --- | --- | --- |
| `LM-COM-01` | P0 | `LIVE-BUG` | `TRG-02`、`TRG-01` | Java Redisson Hash 与 Go SetNX String 共用 `wallet_balance_lock_` 触发 Redis `WRONGTYPE` | [commerce-mines.md](commerce-mines.md) |
| `LM-COM-02` | P0 | `LIVE-BUG` | `TRG-01`、`TRG-04` | `POST /billing/refund` 缺少幂等键，Feign 重试导致 `wallet_account` 重复入账与双流水 | [commerce-mines.md](commerce-mines.md) |
| `LM-COM-03` | P1 | `LATENT-TRAP` | `TRG-03`、`TRG-02` | `wallet_account` 存在 Java/Go/Python 三语言直写，Python 退券返现回滚完全无锁 | [commerce-mines.md](commerce-mines.md) |
| `LM-COM-04` | P1 | `LATENT-TRAP` | `TRG-03`、`TRG-04` | `legacy_cashback_job` 源码存在但 `[E1 STOPPED]`，且 `risk-gateway-prod` 未克隆 | [commerce-mines.md](commerce-mines.md) |
