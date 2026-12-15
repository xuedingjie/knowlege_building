---
id: kb-index
layer: L0
kind: entry
title: ProofKB 工程知识库总导航（L0）
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [总导航, INDEX, L0, 入口, 领域路由, 影响面, 雷区, 防漏剧本]
evidence: policy
updated: 2026-01-01
---

# ProofKB 工程知识库总导航（L0）

> **阅读协议（Mandatory）**：本文件是所有需求排查、PRD 评审、架构设计与故障定位的唯一 `L0` 入口。先运行 `prd-check` / `explore` 定位命中域与触发器，再按 `L0 → L1 → L2 → L3` 只读相关卡片，**禁止全目录扫读**。首次使用请先阅读 [使用手册与证据纪律](README.md)。

## 1. L1 · 术语消歧与业务域路由

先排除同名不同义/字段语义反转，再按改动触及的业务域进入对应路由卡：

| 类别 | 卡片入口 | 覆盖范围与触发器 |
| --- | --- | --- |
| 术语与歧义词 | [术语消歧与字段反转字典](01-glossary/README.md) | 同名字段语义反转、跨服务枚举碰撞、受理/入账/完结混淆、停账与停通知混淆 |
| 业务域（示例） | [核心业务域路由卡](02-domains/core-domain.md) | 核心主单状态机、资金账务、并发竞争、外部回调与客户端契约（`TRG-01`..`TRG-05`） |
| 平台与运行态域 | [平台与运行态域路由卡](02-domains/platform-runtime.md) | 跨仓锁与异步任务、回调验签、客户端协议兼容、动态开关、权限加解密与多租户（`TRG-03`..`TRG-06`） |

## 2. L2 · 纵贯单轨链路（Chains）

针对核心主链路，记录从入口到落库/回调/对账的完整单轨事实与"删一步会炸什么"清单：

| 入口 | 说明 |
| --- | --- |
| [单轨业务链路索引](03-chains/README.md) | 所有垂直单轨链路卡片的注册表与路由 |
| [示例单轨链路卡（模板）](03-chains/track-example.md) | 轨道判定与反向过滤、五层终态边界、删步破坏清单、共享写手与锁模板 |

## 3. L2 · 横切反向影响面（Impact）

只要改到表结构、枚举、定时任务、外部回调、客户端返回或配置开关，先对照下表反查爆炸半径：

| 专题 | 卡片入口 | 解决的核心问题 |
| --- | --- | --- |
| 反向影响触发器 | [变更反向影响触发器矩阵](04-impact/change-triggers.md) | `TRG-01`..`TRG-06` 触发条件、必查资产与防漏动作 |
| 共享表与分布式锁 | [共享资源与跨语言锁注册表](04-impact/shared-resources-locks.md) | 跨仓多写手表清单、Redis 锁协议与 Hash/String `WRONGTYPE` 冲突警示 |
| 客户端兼容契约 | [在线老客户端与跨端兼容契约](04-impact/client-contracts.md) | 老 App/H5/小程序字段、枚举、金额单位、序列化格式兼容红线 |
| 多仓任务竞争 | [多仓定时任务与异步扫描竞争矩阵](04-impact/dual-repo-crons-scanners.md) | 多仓扫描同表、Cron/MQ 竞争与 `E1 RUNNING / STOPPED` 活度状态 |
| 动态开关与配置 | [高风险动态开关与配置语义矩阵](04-impact/switches-config-matrix.md) | 源码默认值 vs E1 实时值、热刷新 vs 重启生效、灰度切流回滚 |
| 鉴权加密与回调 | [鉴权、回调验签、加解密与多租户边界](04-impact/auth-crypto-callbacks-config.md) | 路由鉴权、Webhook 验签/幂等、敏感字段加解密、租户隔离红线 |
| 显式未知边界 | [已知盲区与能力边界注册表（known_gap）](04-impact/known-gaps.md) | 未克隆仓库、全仓确无的能力、未基线化模块与开工前补证门禁 |

## 4. L3 · E1 生产活度、历史雷区与防漏剧本

| 类型 | 卡片入口 | 用途 |
| --- | --- | --- |
| E1 生产活度 | [E1 生产运行态预检与活度分诊卡](04-impact/e1-runtime-card.md) | 区分 `RUNNING` 实弹与 `STOPPED`/休眠死口子、脱敏红线与日志 0 命中防误判 |
| 历史雷区总表 | [历史雷区总索引（LIVE-BUG / LATENT-TRAP）](04-impact/landmines/README.md) | 全量雷区 ID 索引与活度分级总览 |
| 核心域雷区明细 | [核心域雷区明细卡（模板）](04-impact/landmines/core-mines.md) | 典型现存缺陷（`LIVE-BUG`）与潜伏陷阱（`LATENT-TRAP`）记录范式 |
| 探索标准流程 | [新需求 5 步渐进探索 SOP 与对齐卡](05-playbooks/requirement-exploration.md) | `Step 0..4` 排查流程与可直接复制的 6 段式对齐卡模板 |
| PRD 盲区探测 | [PRD 8 大通用盲区探针](05-playbooks/prd-blindspot-probes.md) | `PRD-01`..`PRD-08`：新老切分、隐藏泄漏、账务守恒、删步破坏、逆向止损等 |
| 技设必覆清单 | [技术方案 8 大必覆检查项](05-playbooks/tech-design-mustcovers.md) | `TD-01`..`TD-08`：四锚闭环、锁协议、事务边界、幂等重试、兼容与安全负测 |
| 工程红线路由 | [工程红线路由表](05-playbooks/redline-router.md) | 按 `TRG-01`..`TRG-06` 路由至对应工程防御红线与检查卡片 |

## 5. 最小排查闭环（30 秒起步）

1. 拿到需求后，先跑 `kb.py --config kb.config.json prd-check "<需求摘要>"` 获取初步命中触发器、雷区、盲区探针与 `known_gap`。
2. 对照 [术语消歧字典](01-glossary/README.md) 确认无同名异义或状态语义混淆，再打开命中的 `L1` 域卡与 `L2` 影响面卡。
3. 动手写设计或代码前，对照 [E1 生产预检卡](04-impact/e1-runtime-card.md) 完成活度分诊，避免在已停运口子上浪费工时或漏改真正在跑的实弹链路。
