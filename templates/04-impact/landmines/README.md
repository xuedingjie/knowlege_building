---
id: landmines-index
layer: L3
kind: landmine
title: 历史雷区总索引（LIVE-BUG / LATENT-TRAP）
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [雷区, landmine, LIVE-BUG, LATENT-TRAP, LM-CORE-01, LM-CORE-02, 排雷]
evidence: E2
updated: 2026-01-01
---

# 历史雷区总索引（`LIVE-BUG` / `LATENT-TRAP`）

> **设计原则**：只登记在源码（`E2`）或生产（`E1`）中被实证过的真实隐患，严禁把拍脑袋猜想写进雷区库。每条雷区严格区分两级活度，并与 [E1 生产预检卡](../e1-runtime-card.md) 保持联动。

## 1. 雷区分级定义

| 标签 | 含义 | 处置要求 |
| --- | --- | --- |
| `LIVE-BUG` | **现存实弹缺陷**：所在代码路径处于 `E1 RUNNING`，当前线上或一触发常规流程就会真实出错/资损/越权 | 任何需求触及相关链路必须同步止血或隔离，并在对齐卡中标红置顶 |
| `LATENT-TRAP` | **潜伏架构陷阱**：当前靠巧合/低并发/未开开关/老口径勉强没炸，一旦新需求复用、切流、放量或删步就会立刻引爆 | 新需求复用或改动相邻逻辑前必须先满足前置防爆条件 |

## 2. 全量雷区索引表（100% 覆盖校验门禁）

> **校验硬约束**：`04-impact/landmines/` 目录下所有明细文件中的每一个 `LM-*` 编号，必须 100% 在下表出现且全库编号唯一；每条明细必须带行内 `TRG-XX` 标记。

| 雷区 ID | 活度分级 | 严重度 | 关联触发器 | 摘要 | 明细卡片 |
| --- | --- | --- | --- | --- | --- |
| `LM-CORE-01` | `LIVE-BUG` | `P0` | `TRG-02` / `TRG-03` | 示例：分布式锁释放早于数据库事务提交，高并发退款/扣款出现并发超扣 | [核心域雷区明细](core-mines.md) |
| `LM-CORE-02` | `LATENT-TRAP` | `P1` | `TRG-01` / `TRG-03` | 示例：存量定时扫表任务未按业务轨道反向过滤，新业务共用 `orders` 表会被误关单 | [核心域雷区明细](core-mines.md) |

## 3. 分域雷区文件组织规范

随着雷区数量增长，按业务域拆分为独立明细卡（单卡不超过 220 行），并在本表及 [INDEX.md](../../INDEX.md) 登记：
- `core-mines.md`：核心业务域主单、账务、并发雷区（编号前缀 `LM-CORE-XX`）；
- 按需扩展：`payment-mines.md`（`LM-PAY-XX`）、`platform-mines.md`（`LM-PLT-XX`）等。
- 当某条 `LIVE-BUG` 已在 `origin/master` 彻底修复并经生产验证后，可移出或降级标注 `[FIXED]` 并更新 `updated` 日期，避免长期噪声干扰 `prd-check` 召回。
