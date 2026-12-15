---
id: acme-kb-index
layer: L0
kind: entry
title: AcmeShop 工程知识库总导航（L0）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [AcmeShop, INDEX, L0, 总导航, 订单, 钱包, 优惠券, 退款, 雷区]
evidence: policy
updated: 2026-01-15
---

# AcmeShop 工程知识库总导航（L0）

> **渐进阅读协议**：先运行 `kb.py --config examples/acmeshop/kb/kb.config.json prd-check "<需求>"` 定位触发器与共享写手，再按 `L0 → L1 → L2 → L3` 只读相关卡片。证据纪律见 [使用说明](README.md)。

## 1. L1 · 术语消歧与业务域路由

| 类别 | 卡片入口 | 覆盖范围与触发器 |
| --- | --- | --- |
| 术语消歧 | [术语消歧与状态语义字典](01-glossary/README.md) | 部分退款 vs 关闭、返现扣回 vs 退款入账、优惠券退还 vs 过期 |
| 订单域 | [订单与逆向退款域](02-domains/orders.md) | `orders` 主状态、部分退款入口、未支付自动关单（`TRG-01`、`TRG-02`、`TRG-04`） |
| 钱包账务域 | [钱包账务与资金结算域](02-domains/payments-wallet.md) | `wallet_account`、`refund_record`、跨语言锁与幂等（`TRG-01`、`TRG-02`、`TRG-04`） |
| 促销营销域 | [优惠券与营销激励域](02-domains/promotions.md) | `user_coupon`、退券返现回滚、定时过期与休眠任务（`TRG-02`、`TRG-03`） |

## 2. L2 · 纵贯单轨链路（Chains）

| 入口 | 说明 |
| --- | --- |
| [单轨业务链路索引](03-chains/README.md) | 全部单轨链路注册表 |
| [订单部分退款与钱包入账单轨](03-chains/track-order-refund.md) | `acme-order-java` → Feign → `acme-billing-go` 全链路与删步破坏清单 |
| [退券与返现回滚单轨](03-chains/track-coupon-wallet.md) | `acme-promo-py` 退券 + 返现扣回与 `wallet_account` 并发竞争 |

## 3. L2 · 横切反向影响面（Impact）

| 专题 | 卡片入口 | 解决的核心问题 |
| --- | --- | --- |
| 反向触发器 | [变更反向影响触发器矩阵](04-impact/change-triggers.md) | `TRG-01`..`TRG-04` 路由表与必查资产 |
| 共享表与锁 | [共享资源与跨语言锁注册表](04-impact/shared-resources-locks.md) | `wallet_account` 三语言写手与 `wallet_balance_lock_` WRONGTYPE 冲突 |
| 客户端契约 | [客户端与跨服务接口契约](04-impact/client-contracts.md) | `/order/refund` 与 `/billing/refund` 请求/响应与金额单位约定 |
| 多仓定时任务 | [多仓定时任务与批处理竞争矩阵](04-impact/dual-repo-crons-scanners.md) | `OrderAutoCancelJob`、`expire_coupons_job`、`legacy_cashback_job` |
| 动态开关 | [高风险开关与配置矩阵](04-impact/switches-config-matrix.md) | 退款风控开关、Feign 重试配置、退券自动回滚开关 |
| 鉴权与回调 | [鉴权、签名与幂等边界](04-impact/auth-crypto-callbacks-config.md) | 内部 Feign 鉴权、风控网关超时降级、退款幂等键规范 |
| 显式盲区 | [已知盲区与未克隆服务注册表](04-impact/known-gaps.md) | 未克隆生产服务 `risk-gateway-prod` (`uncloned_known_gap`) |

## 4. L3 · E1 生产活度、雷区与防漏剧本

| 类型 | 卡片入口 | 用途 |
| --- | --- | --- |
| E1 生产活度 | [E1 生产运行态活度分诊卡](04-impact/e1-runtime-card.md) | `RUNNING` 实弹任务 vs `STOPPED` 休眠死口子分诊 |
| 雷区总索引 | [历史雷区总索引](04-impact/landmines/README.md) | `LM-COM-01`..`LM-COM-04` 总索引 |
| 电商域雷区 | [交易、钱包与促销雷区明细](04-impact/landmines/commerce-mines.md) | 2 条 `LIVE-BUG` + 2 条 `LATENT-TRAP` 实证明细 |
| 探索 SOP | [需求 5 步渐进探索与对齐卡](05-playbooks/requirement-exploration.md) | 6 段式对齐卡模板与执行步骤 |
| PRD 探针 | [PRD 盲区探针清单](05-playbooks/prd-blindspot-probes.md) | 金额守恒、并发锁、休眠任务、外部风控盲区探测 |
| 技设必覆 | [技术方案必覆检查项](05-playbooks/tech-design-mustcovers.md) | 锁协议统一、幂等键、事务边界、负向测试 |
| 红线路由 | [工程红线路由表](05-playbooks/redline-router.md) | 按 `TRG-01`..`TRG-04` 快速映射必守工程红线 |
