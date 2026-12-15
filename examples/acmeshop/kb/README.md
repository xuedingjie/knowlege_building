---
id: acme-kb-readme
layer: L0
kind: entry
title: AcmeShop 知识库使用说明与证据纪律
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [AcmeShop, 使用说明, 证据分级, ProofCore, E1, E2, 渐进阅读]
evidence: policy
updated: 2026-01-15
---

# AcmeShop 知识库使用说明与证据纪律

本目录是 **AcmeShop（虚构跨语言电商平台）** 的完整 L0–L3 原子知识库，演示如何用 **ProofKB** 将 Java / Go / Python 三语言源码事实与生产运行态活度（E1）融合为 AI 友好的排雷底座。返回总导航请见 [INDEX.md](INDEX.md)。

## 1. 四层拓扑与阅读纪律

| 层级 | 目录 | 职责 | 阅读规则 |
| --- | --- | --- | --- |
| `L0` | [INDEX.md](INDEX.md) | 唯一入口与路由索引 | 每次任务从 `prd-check` / `INDEX.md` 起步 |
| `L1` | `01-glossary/`、`02-domains/` | 术语消歧与 3 个业务域路由卡 | 仅加载需求命中的域卡，禁止全扫 |
| `L2` | `03-chains/`、`04-impact/` | 纵贯单轨链路 + 横切反向影响面 | 按 `TRG-01`..`TRG-04` 精准下钻 |
| `L3` | `04-impact/e1-runtime-card.md`、`04-impact/landmines/`、`05-playbooks/` | E1 生产活度、雷区明细与 SOP 剧本 | 写设计/代码前逐条勾选 |

## 2. 证据等级纪律（E1 / E2 / E3）

- **E1（生产运行态事实）**：只读观测到的现网调度状态（`RUNNING` vs `STOPPED`）、真实开关配置与现网流量；记录在 [E1 生产活度卡](04-impact/e1-runtime-card.md)。
- **E2（静态源码与 ProofCore 事实）**：由 `build_proofcore.py` 从 `sample-repos/` 扫描生成的表写手、锁协议、入口路由、枚举常量与跨仓调用边。
- **E3（历史文档或口头约定）**：仅作背景参考，绝不能覆盖 E1/E2 实证。
- **硬红线**：源码存在 (`E2`) 不代表生产在跑 (`E1 RUNNING`)；如 `legacy_cashback_job` 在源码中存在但生产已停运 (`[E1 STOPPED]`)。

## 3. 常用命令

```bash
python engine/build_proofcore.py --config examples/acmeshop/kb/kb.config.json --scan-working-tree
python engine/kb.py --config examples/acmeshop/kb/kb.config.json prd-check "用户申请部分退款同时退还优惠券并扣减钱包余额"
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --table wallet_account
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --lock wallet_balance_lock_
python engine/kb.py --config examples/acmeshop/kb/kb.config.json validate --strict-size
```
