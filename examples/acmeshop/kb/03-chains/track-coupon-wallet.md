---
id: acme-chain-coupon-wallet
layer: L2
kind: chain
title: 退券与返现回滚单轨（CHAIN-02）
domains: [promotions, payments-wallet]
triggers: [TRG-02, TRG-03]
tables: [user_coupon, wallet_account]
locks: [wallet_balance_lock_]
repos: []
keywords: [退券, 优惠券, 返现回滚, acme-promo-py, coupon_worker, user_coupon, wallet_account, expire_coupons_job]
evidence: code_verified
updated: 2026-01-15
---

# 退券与返现回滚单轨（CHAIN-02）

## 1. 轨道判定与调用拓扑

```text
部分退款后触发营销补偿回滚 (acme-promo-py: promo/coupon_worker.py)
  ├─> rollback_coupon_on_refund(coupon_id, user_id, cashback_cents)
  │     1. UPDATE user_coupon SET status = 1 (UNUSED) WHERE id = ?
  │     2. UPDATE wallet_account SET balance = balance - ? WHERE user_id = ?  <-- 无锁旁路直写!
  ├─> [E1 RUNNING] expire_coupons_job()
  │     每日扫表将 expire_at < NOW() 的 UNUSED(1) 券置为 EXPIRED(4)
  └─> [E1 STOPPED] legacy_cashback_job()
        历史返现补发任务，源码仍在但生产调度已停运
```

## 2. 跨仓并发竞争点

1. **三语言共享写 `wallet_account`（`LM-COM-03`）**：当用户申请部分退款同时退还优惠券并扣减钱包返现时，`acme-order-java`、`acme-billing-go` 与 `acme-promo-py` 三方可能并发执行 `UPDATE wallet_account`，而 Python 侧完全未获取 `wallet_balance_lock_`。
2. **退券后立即过期陷阱（`TRG-03`）**：`rollback_coupon_on_refund` 未重置 `expire_at`，若原券已过有效期，当晚 `expire_coupons_job` 会立即将其置为 `EXPIRED(4)`。
3. **误改休眠代码陷阱（`LM-COM-04`）**：`legacy_cashback_job` 虽写 `wallet_account`，但生产 `[E1 STOPPED]`，不应作为新需求的实弹承载入口。

## 3. “删一步会炸什么”清单

- **若直接把返现扣减保留在 Python 无锁直写**：高并发下可能出现“钱包余款扣穿负值”或与退款入账竞态丢失。
- **若只恢复 `user_coupon.status = 1` 不处理有效期**：用户收到“退券成功”通知几小时后优惠券自动失效，触发高频客诉。

## 4. 关联卡片

- [共享资源与锁](../04-impact/shared-resources-locks.md) · [多仓定时任务矩阵](../04-impact/dual-repo-crons-scanners.md) · [E1 生产活度卡](../04-impact/e1-runtime-card.md)
