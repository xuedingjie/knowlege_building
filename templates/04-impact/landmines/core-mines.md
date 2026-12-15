---
id: landmines-core
layer: L3
kind: landmine
title: 核心域雷区明细卡（示例模板）
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [核心域雷区, LM-CORE-01, LM-CORE-02, LIVE-BUG, LATENT-TRAP, 锁提前释放, 扫表误杀]
evidence: E2
updated: 2026-01-01
---

# 核心域雷区明细卡（示例模板）

> **模板说明**：以下 2 条为通用示范条目，展示标准结构（ID + 活度标签 + 严重度 + 行内 `TRG-XX` + E1 状态 + 源码锚点 + 触发条件 + 避坑动作）。初始化项目知识库时，请替换为本司真实源码实证雷区，并同步更新 [历史雷区总索引](README.md)。

### LM-CORE-01 | LIVE-BUG | P0 | 分布式锁在事务提交前释放导致并发超扣/超退（`TRG-02` / `TRG-03`）

- **E1 活度状态**：`E1 RUNNING`（示例：退款与账务扣减接口在线持续承载流量，见 [E1 生产预检卡](../e1-runtime-card.md)）。
- **E2 源码锚点（替换真实位置）**：`<billing-service>:RefundServiceImpl.applyRefund(...)`（`@Transactional` 注解包裹方法，方法体内 `try/finally` 释放分布式锁）。
- **根因与爆炸机制**：请求 A 在事务尚未 `COMMIT` 前就在 `finally` 中释放 Redis 锁；并发请求 B 立即拿到锁并在默认隔离级别（RR/RC）下读到 A 提交前的旧余额，导致同一主单被重复退款或余额扣穿。
- **关联资源**：`ledger_account`、`orders`（参考 [共享资源与锁注册表](../shared-resources-locks.md)）。
- **必须执行的避坑 / 修复动作**：
  1. 将加锁/解锁提升到事务外层（编程式事务或在非事务 Facade 层先拿锁、再调事务方法、事务提交后释放锁）；
  2. 数据库层同步补充幂等唯一索引（`uk_refund_req_no`）与余额条件更新（`WHERE available_balance >= :amt`），禁止仅依赖 Redis 锁兜底。

### LM-CORE-02 | LATENT-TRAP | P1 | 存量定时扫表任务未反向过滤新业务轨道（`TRG-01` / `TRG-03`）

- **E1 活度状态**：`E1 RUNNING`（示例：存量关单/结算 Job 在调度中心运行中；当前因 `orders` 仅存单一业务类型暂未触发，属潜伏陷阱）。
- **E2 源码锚点（替换真实位置）**：`<order-service>:OrderTimeoutCloseJob.scanPendingOrders(...)`（SQL 仅过滤 `status = 'CREATED' AND expire_at < NOW()`，未限定 `biz_type`）。
- **根因与爆炸机制**：只要新需求复用 `orders` 表引入不同超时规则或异步确认流程的新轨道（如先享后付、周期扣款、线下对公转账），存量扫描器就会把新轨订单当成普通订单直接超时关闭，引发状态撕裂或客诉。
- **关联资源**：`orders`（参考 [多仓任务竞争矩阵](../dual-repo-crons-scanners.md) 与 [示例单轨链路](../../03-chains/track-example.md)）。
- **必须执行的避坑 / 修复动作**：
  1. 凡往共享主表新增业务类型/新状态，必须用 `kb.py impact --table orders` 拉全所有扫表任务；
  2. 为存量 `E1 RUNNING` 扫表 SQL 补齐显式 `biz_type IN (...)` 白名单或反向排除条件，并在单测中覆盖"新轨记录不被旧 Job 误扫"的负向用例。
