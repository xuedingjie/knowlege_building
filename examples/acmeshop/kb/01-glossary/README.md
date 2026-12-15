---
id: acme-glossary
layer: L1
kind: glossary
title: AcmeShop 术语消歧与状态语义字典
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [术语, 消歧, 状态码, 部分退款, 钱包余额, 优惠券, 金额单位, 分]
evidence: code_verified
updated: 2026-01-15
---

# AcmeShop 术语消歧与状态语义字典

本卡消除需求评审与跨语言（Java / Go / Python）协作中最易混淆的术语、状态码与金额口径。

## 1. 高危歧义词对照表

| 术语 / 字段 | 常见误解 | 真实源码语义（E2） | 关联触发器 |
| --- | --- | --- | --- |
| **部分退款 (`PARTIAL_REFUNDED = 30`)** | 以为订单已彻底终结不再参与后续退款 | `orders.status = 30` 允许继续二次部分退款，需校验 `refunded_amount + delta <= total_amount` | `TRG-01` |
| **退款入账 vs 返现扣回** | 以为退款只增加 `wallet_account.balance` | 退款流程先在 Java 侧扣减返现 (`balance - rebate`)，再由 Go 侧入账退款 (`balance + refund`)，双写同表 | `TRG-02` |
| **退券 (`CouponStatus.UNUSED = 1`)** | 以为退券后券永不过期 | `rollback_coupon_on_refund` 仅改回 `status = 1`，若 `expire_at < NOW()`，当晚 `expire_coupons_job` 会立即置为 `EXPIRED (4)` | `TRG-03` |
| **金额字段 (`amount` / `balance`)** | 误以为按“元”存储小数 | 全系统统一使用**整数分（cents）**；前端展示除以 100，禁止浮点运算 | `TRG-02` |
| **休眠返现任务 (`legacy_cashback_job`)** | 看到 Python 源码存在就以为线上在发返现 | 源码存在 (`E2`) 但生产调度器已停用 (`[E1 STOPPED]`)，详见 [E1 活度卡](../04-impact/e1-runtime-card.md) | `TRG-03` |
| **风控前置校验 (`risk-gateway-prod`)** | 以为全链路都在 3 个已克隆仓内 | 生产退款前需经未克隆服务 `risk-gateway-prod` 放行，见 [已知盲区](../04-impact/known-gaps.md) | `TRG-04` |

## 2. 跨语言核心状态码速查

- **订单状态 `orders.status`**（`OrderStatusEnum.java`）：`PENDING(10)` 待支付 → `PAID(20)` 已支付 → `PARTIAL_REFUNDED(30)` 部分退款 → `CLOSED(40)` 已关闭。
- **退款流水状态 `refund_record.status`**（`status.go`）：`RefundPending(1)` 处理中、`RefundSuccess(2)` 成功、`RefundFailed(3)` 失败。
- **优惠券状态 `user_coupon.status`**（`enums.py`）：`UNUSED(1)` 未使用、`LOCKED(2)` 下单锁定、`USED(3)` 已核销、`EXPIRED(4)` 已过期。
