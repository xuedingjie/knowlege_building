---
id: acme-playbook-explore
layer: L3
kind: playbook
title: 新需求 5 步渐进探索 SOP 与 6 段式对齐卡
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [SOP, 探索流程, 对齐卡, prd-check, 6段式对齐卡]
evidence: policy
updated: 2026-01-15
---

# 新需求 5 步渐进探索 SOP 与 6 段式对齐卡

## 1. 5 步渐进探索 SOP

1. **Step 0 · 机器预筛**：运行 `kb.py --config examples/acmeshop/kb/kb.config.json prd-check "<需求摘要>"`，读取命中的触发器、共享表、锁冲突、`LIVE-BUG`、E1 活度与 `known_gap`。
2. **Step 1 · 术语消歧**：读 [术语消歧字典](../01-glossary/README.md)，确认金额单位（分）、部分退款终态、退券有效期口径无歧义。
3. **Step 2 · 域与单轨下钻**：只打开命中的 `02-domains/*.md` 与 `03-chains/track-*.md`。
4. **Step 3 · 反向影响面与 E1 活度分诊**：读命中的 `04-impact/*.md` 与 [E1 生产活度卡](../04-impact/e1-runtime-card.md)，区分 `[E1 RUNNING]` 实弹与 `[E1 STOPPED]` 休眠代码。
5. **Step 4 · 输出 6 段式对齐卡**：向产品/研发呈现结构化结论，拍板后再写设计或代码。

## 2. 6 段式对齐卡模板

1. **真实业务目标与涉及域**：本需求触及哪些域、哪条单轨链路。
2. **命中触发器与爆炸半径**：`TRG-XX`、跨仓共享写手表、跨语言锁与调用边。
3. **高危雷区（`LIVE-BUG` / `LATENT-TRAP`）**：哪些现存缺陷必须顺带治理或绕行。
4. **E1 生产活度与 `known_gap`**：哪些任务在线实弹、哪些已停运、哪些未克隆服务需提前对齐。
5. **待拍板 PRD 盲区问题**：给产品/业务的 3–5 个二选一或边界确认问题。
6. **技术方案必覆守卫与最小验证集**：锁协议、幂等键、事务边界、负向测试。
