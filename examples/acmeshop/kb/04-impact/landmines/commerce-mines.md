---
id: acme-landmines-commerce
layer: L3
kind: landmine
title: AcmeShop 交易、钱包与促销雷区明细（LM-COM-01..04）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [LM-COM-01, LM-COM-02, LM-COM-03, LM-COM-04, WRONGTYPE, 幂等, 三语言写手, legacy_cashback_job]
evidence: code_verified
updated: 2026-01-15
---

# AcmeShop 交易、钱包与促销雷区明细（LM-COM-01..04）

返回总索引见 [历史雷区总索引](README.md)。

### LM-COM-01 [P0][LIVE-BUG] 跨语言锁协议冲突导致 Redis `WRONGTYPE`（`TRG-02`、`TRG-01`）

- **代码证据**：`acme-order-java` (`OrderRefundService.java`) 使用 `redissonClient.getLock("wallet_balance_lock_" + userId)`（Redis **Hash** 协议）；`acme-billing-go` (`refund_service.go`) 使用 `redisClient.SetNX(ctx, "wallet_balance_lock_"+userID, ...)`（Redis **String** 协议）。
- **危害**：部分退款请求由 Java 持锁期间同步 Feign 调用 Go，Go 侧立即撞上同一 Key 的 Hash 类型，触发 `WRONGTYPE` 报错或互斥失效，阻塞正常退款。
- **规避要求**：严禁跨语言混用 Redisson Hash 与原生 String `SetNX`；统一钱包写权至 `acme-billing-go` 或统一为带 `owner_token` 的 Lua String 锁。

### LM-COM-02 [P0][LIVE-BUG] `POST /billing/refund` 缺幂等键致重试双入账（`TRG-01`、`TRG-04`）

- **代码证据**：`BillingFeignClient.java` 调用 `POST /billing/refund` 仅传 `(orderId, userId, amountCents)`；`acme-billing-go` (`refund_service.go`) 直接执行 `UPDATE wallet_account` 与 `INSERT INTO refund_record` 无唯一幂等键校验。
- **危害**：网络抖动超时触发重试或重复点击，会导致用户钱包被重复加款且产生重复 `refund_record` 流水，造成直接资损。
- **规避要求**：引入 `refundRequestId` 并在 `refund_record` 建立唯一索引，同事务先判重/插流水再增减余额。

### LM-COM-03 [P1][LATENT-TRAP] `wallet_account` 三语言直写且 Python 侧无锁（`TRG-03`、`TRG-02`）

- **代码证据**：`acme-promo-py` (`promo/coupon_worker.py:rollback_coupon_on_refund`) 在退券时直接 `UPDATE wallet_account SET balance = balance - %s`，未获取 `wallet_balance_lock_` 且未校验 `balance >= %s`。
- **危害**：用户申请“部分退款 + 退还优惠券 + 扣减返现”时，Python 与 Java/Go 并发写同一用户钱包行，可能扣穿负余额或导致余额更新覆盖。
- **规避要求**：营销返现扣回统一收口调用 `acme-billing-go` 账务接口，并在 SQL 加 `AND balance >= ?` 保护。

### LM-COM-04 [P1][LATENT-TRAP] 休眠任务误改与未克隆风控网关盲区（`TRG-03`、`TRG-04`）

- **代码证据**：`acme-promo-py` 中 `legacy_cashback_job` 源码仍在但 `[E1 STOPPED]`，而 `OrderAutoCancelJob` 与 `expire_coupons_job` 为 `[E1 RUNNING]`；同时生产前置风控服务 `risk-gateway-prod` 未克隆在工作区。
- **危害**：若仅凭静态搜索改造 `legacy_cashback_job` 会白做无用功；若忽略 `risk-gateway-prod` 与 `expire_coupons_job` 的夜间扫表窗口，会导致退券秒过期或退款被风控拦截。
- **规避要求**：开工前必核对 [E1 生产活度卡](../e1-runtime-card.md) 与 [已知盲区](../known-gaps.md)。
