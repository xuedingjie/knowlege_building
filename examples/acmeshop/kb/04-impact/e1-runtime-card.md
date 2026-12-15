---
id: acme-e1-runtime
layer: L3
kind: impact
title: AcmeShop E1 生产运行态预检与活度分诊卡
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [E1, 生产活度, RUNNING, STOPPED, OrderAutoCancelJob, expire_coupons_job, legacy_cashback_job, risk-gateway-prod]
evidence: runtime_verified
updated: 2026-01-15
---

# AcmeShop E1 生产运行态预检与活度分诊卡

> **铁律（E1 ≠ E2）**：源码存在 (`E2`) 绝不等于生产在跑 (`E1 RUNNING`)。修改任何定时任务、共享表写手或外部开关前，先按本卡区分**实弹运行链路**与**已停运休眠死口子**。

## 1. 现网定时任务活度分诊（只读调度中心实测）

- **`[E1 RUNNING]` `OrderAutoCancelJob`（`acme-order-java`，`@XxlJob`，每分钟执行）**：持续扫描 `orders.status = 10 AND expire_at < NOW()` 并关单为 `40`；任何订单状态机调整必查此任务防误关单（`TRG-01`）。
- **`[E1 RUNNING]` `expire_coupons_job`（`acme-promo-py`，每日 00:05 Cron）**：持续扫描 `user_coupon.status = 1 AND expire_at < NOW()` 并置为 `EXPIRED(4)`；退还优惠券未延期会在次日凌晨被立即扫过期（`TRG-03`）。
- **`[E1 STOPPED]` `legacy_cashback_job`（`acme-promo-py`，2025-10 起在生产调度器下线）**：源码中仍保留对 `wallet_account` 的 `UPDATE`（`E2` 存在），但生产零调度零流量；切勿基于它设计新返现逻辑，也不要将其误判为当前 `wallet_account` 线上并发事故元凶（`TRG-03`、`TRG-02`）。

## 2. 现网关键链路与高危配置实测

- **`[E1 RUNNING]` `POST /order/refund` → `POST /billing/refund` 跨语言退款链路**：生产日均实弹流量在线；`wallet_balance_lock_` 存在 Java Redisson Hash 与 Go SetNX String 的 `WRONGTYPE` 冲突实发风险（`TRG-01`、`TRG-02`）。
- **`[E1 RUNNING]` `risk-gateway-prod` 反欺诈前置网关（`uncloned_known_gap`）**：生产 `refund.risk.gateway.enabled = true` 在线拦截异常退款，改退款金额拆分与重试前必走 E1 核对（`TRG-04`）。
- **日志 0 命中防误判规则**：若只读日志检索某接口或任务返回 0 条，先核对时间窗口、路由前缀改写、采样率与日志库分区，再结合调度器状态综合判定，严禁单凭单次 0 命中草率宣布停运（`TRG-01`、`TRG-03`、`TRG-04`）。
