---
id: acme-playbook-td-mustcovers
layer: L3
kind: playbook
title: AcmeShop 技术方案必覆检查项（TD-01..TD-05）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [技术方案, 必覆项, TD-01, TD-05, 锁协议, 幂等, 事务边界, 单写手, 负向测试]
evidence: policy
updated: 2026-01-15
---

# AcmeShop 技术方案必覆检查项（`TD-01`..`TD-05`）

### TD-01 · 消除跨语言 `WRONGTYPE` 锁冲突与收口单写手（`TRG-02`）
- 明确说明是否已将 `wallet_account` 写权收口至 `acme-billing-go`，或统一锁协议，严禁 Java Redisson Hash 与 Go SetNX String 共用 `wallet_balance_lock_`。

### TD-02 · 跨服务幂等键与数据库唯一约束（`TRG-01`、`TRG-04`）
- `POST /billing/refund` 必须携带 `refundRequestId` 并落地 `refund_record` 唯一索引，保证 Feign 超时重试与并发重放绝不双入账。

### TD-03 · 事务边界与外部风控 RPC 隔离（`TRG-02`、`TRG-04`）
- 风控校验与跨服务 HTTP 调用严禁包在本地数据库事务与分布式锁内，显式声明连接/读取超时与降级策略。

### TD-04 · 余额条件 CAS 守卫与负向并发测试（`TRG-02`、`TRG-03`）
- 所有钱包扣减 SQL 带 `AND balance >= ?` 守卫，并补充“并发部分退款 + 退券返现扣回”集成测试与越权 `403` 负向测试。

### TD-05 · E1 活度核对与灰度开关回滚（`TRG-03`、`TRG-04`）
- 上线 Checklist 明确不改动停运的 `legacy_cashback_job`（`[E1 STOPPED]`），并列出 `risk-gateway-prod` 联调与开关回滚步骤。
