---
id: acme-impact-crons
layer: L2
kind: impact
title: 多仓定时任务与批处理竞争矩阵
domains: [orders, promotions]
triggers: [TRG-01, TRG-03]
tables: [orders, user_coupon, wallet_account]
locks: []
repos: []
keywords: [定时任务, XXL-JOB, OrderAutoCancelJob, expire_coupons_job, legacy_cashback_job, RUNNING, STOPPED]
evidence: runtime_verified
updated: 2026-01-15
---

# 多仓定时任务与批处理竞争矩阵

| 任务名 | 所属仓库 / 文件 | 调度方式 | 写表范围 | E1 生产状态 | 并发竞争与注意事项 |
| --- | --- | --- | --- | --- | --- |
| `OrderAutoCancelJob` | `acme-order-java` (`OrderAutoCancelJob.java`) | `@XxlJob` 每分钟 | `orders` (`status: 10 → 40`) | **`[E1 RUNNING]`** | 仅扫 `status = 10`；若新增中间支付态须同步更新 SQL 条件，防误关单（`TRG-01`） |
| `expire_coupons_job` | `acme-promo-py` (`coupon_worker.py`) | 每日 00:05 Cron | `user_coupon` (`status: 1 → 4`) | **`[E1 RUNNING]`** | 与退券恢复 `UNUSED(1)` 竞争：退回过期券会在凌晨立即失效（`TRG-03`） |
| `legacy_cashback_job` | `acme-promo-py` (`coupon_worker.py`) | 旧版批处理（已下线） | `wallet_account` | **`[E1 STOPPED]`** | 仅剩历史源码 (`E2`)，生产已停运；禁止在此任务上叠加新逻辑（`TRG-03`） |

> 完整生产运行态核验记录与防误判规则见 [E1 生产活度卡](e1-runtime-card.md)。
