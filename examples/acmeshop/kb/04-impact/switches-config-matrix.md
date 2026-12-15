---
id: acme-impact-switches
layer: L2
kind: impact
title: 高风险动态开关与配置语义矩阵
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, user_coupon]
locks: []
repos: []
keywords: [开关, 配置, Feign重试, 风控开关, 退券开关, 灰度, 回滚]
evidence: runtime_verified
updated: 2026-01-15
---

# 高风险动态开关与配置语义矩阵

| 配置 / 开关键（不存密钥） | 生效服务 | 源码默认 (`E2`) | E1 现网值 | 生效方式与风险说明 |
| --- | --- | --- | --- | --- |
| `refund.risk.gateway.enabled` | `acme-order-java` / `risk-gateway-prod` | `true` | `true` | 热刷新；关闭将绕过反欺诈拦截，禁止在未审批情况下降级放行（`TRG-04`） |
| `feign.client.acme-billing-go.retry` | `acme-order-java` | `disabled (0)` | `0` | 需重启；在 `LM-COM-02` 幂等键上线前**严禁开启重试**，否则超时必致重复入账（`TRG-01`、`TRG-04`） |
| `promo.coupon.rollback.extend_days` | `acme-promo-py` | `0`（不顺延） | `0` | 热刷新；为 `0` 时退回的已过期券将在次日 `expire_coupons_job` 被立刻置为 `EXPIRED`（`TRG-03`） |
| `wallet.ledger.single_writer_mode` | `acme-order-java` / `acme-promo-py` | `false`（计划中） | `false` | 灰度开关；用于将 Java/Python 钱包写操作逐步收口至 `acme-billing-go`（`TRG-02`） |
