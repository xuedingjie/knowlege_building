---
id: acme-domain-promotions
layer: L1
kind: domain
title: 优惠券与营销激励域（promotions）
domains: [promotions]
triggers: [TRG-02, TRG-03]
tables: [user_coupon, wallet_account]
locks: [wallet_balance_lock_]
repos: []
keywords: [优惠券, 促销, 退券, 过期任务, acme-promo-py, user_coupon, expire_coupons_job, legacy_cashback_job]
evidence: code_verified
updated: 2026-01-15
---

# 优惠券与营销激励域（promotions）

## 1. 域职责与核心边界

- **核心服务**：`acme-promo-py`（Python 后台任务与营销账务脚本）。
- **核心入口**（`promo/coupon_worker.py`）：
  - `rollback_coupon_on_refund`：部分/全额退款时退还优惠券并扣回已发营销返现。
  - `expire_coupons_job`（`[E1 RUNNING]`）：每日定时将过期未用券置为 `EXPIRED(4)`。
  - `legacy_cashback_job`（`[E1 STOPPED]`）：历史返现补发任务，源码仍保留但生产已停运。
- **核心数据表**：`user_coupon`（权威写手）与 `wallet_account`（旁路直写返现扣减/发放）。

## 2. 触发器与必读下钻卡片

| 触发器 | 本域高风险变更场景 | 必读 L2/L3 卡片 |
| --- | --- | --- |
| `TRG-02` | 营销返现回滚直写 `wallet_account` 引发三语言无锁并发竞争 | [退券与返现回滚单轨](../03-chains/track-coupon-wallet.md)、[共享资源与锁](../04-impact/shared-resources-locks.md) |
| `TRG-03` | 优惠券状态流转、退券有效期重算、区分在跑与停运批处理任务 | [多仓定时任务矩阵](../04-impact/dual-repo-crons-scanners.md)、[E1 生产活度卡](../04-impact/e1-runtime-card.md) |

## 3. 本域不变量与高危红线

1. **禁止旁路无锁直写 `wallet_account`**：`rollback_coupon_on_refund` 当前未加 `wallet_balance_lock_` 且未走 `acme-billing-go` 账务接口，与退款入账并发时可能触发余额覆盖丢失（`TRG-02`，见 `LM-COM-03`）。
2. **退券须明确有效期策略**：部分退款退券若未顺延 `expire_at`，`expire_coupons_job` 会于次日凌晨立刻将其标记为 `EXPIRED(4)`，导致客诉（`TRG-03`）。
3. **开工前先做 E1 活度分诊**：切勿在已停运的 `legacy_cashback_job`（`[E1 STOPPED]`）上堆砌新逻辑，先核对 [E1 生产活度卡](../04-impact/e1-runtime-card.md)（`TRG-03`）。
