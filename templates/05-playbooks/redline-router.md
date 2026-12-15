---
id: redline-router
layer: L3
kind: playbook
title: 工程红线路由表（TRG-01..TRG-06）
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [工程红线, 路由表, 规避原则, 守卫, TRG-01, TRG-06]
evidence: policy
updated: 2026-01-01
---

# 工程红线路由表（`TRG-01`..`TRG-06`）

> **用法**：当 `kb.py prd-check` 或代码审查命中某个 `TRG-XX` 时，通过本表一步定位对应的工程红线与必须执行的核查卡片。团队如有独立编码规范库，可在初始化本项目 KB 后将具体条款摘要沉淀到对应影响面卡片中。

## 1. 触发器 → 工程红线路由矩阵

| 触发器 | 高风险改动类别 | 强制工程防御红线（不可突破） | 必读知识库卡片 |
| --- | --- | --- | --- |
| `TRG-01` | 核心状态机与对外可见性 | 五层状态分离维护；新状态必须核对全仓 `switch/WHERE` 与可见性过滤；复用旧链必须补齐反向过滤与删步破坏验证 | [术语消歧字典](../01-glossary/README.md)、[示例单轨链路](../03-chains/track-example.md)、[PRD 盲区探针](prd-blindspot-probes.md) |
| `TRG-02` | 资金账务、余额与退款对账 | 账务明细严格守恒并显式落盘尾差；区分受理/入账/完结三态；余额扣减与退款必须有 DB 唯一键与条件 CAS 守卫 | [核心业务域](../02-domains/core-domain.md)、[核心域雷区](../04-impact/landmines/core-mines.md)、[技设必覆清单](tech-design-mustcovers.md) |
| `TRG-03` | 跨仓共享表、分布式锁与异步任务竞争 | 同实体禁止跨语言混用 Hash/String 锁防 `WRONGTYPE`；锁释放必须在事务提交之后；先查 E1 任务活度再改扫表 SQL，禁全字段覆盖写 | [共享资源与锁](../04-impact/shared-resources-locks.md)、[多仓任务竞争](../04-impact/dual-repo-crons-scanners.md)、[E1 生产预检](../04-impact/e1-runtime-card.md) |
| `TRG-04` | 外部第三方集成与异步回调验签 | 外部调用经集成 Facade 隔离且严禁放进 DB 长事务；回调先验签防重放再幂等落库；超时 `UNKNOWN` 走查单补偿禁止盲目重试 | [鉴权回调与加密](../04-impact/auth-crypto-callbacks-config.md)、[技设必覆清单](tech-design-mustcovers.md) |
| `TRG-05` | 老客户端协议兼容与跨端身份 | 只增不删只宽不严；冻结字段类型与分/元单位；64 位 ID 转字符串；未知枚举按版本降级映射；下线入口需后端同步收敛 | [老客户端兼容契约](../04-impact/client-contracts.md)、[已知盲区注册表](../04-impact/known-gaps.md) |
| `TRG-06` | 动态开关、权限隔离、加解密与多租户 | 源码默认值不等同于 E1 线上值；核实热刷新与非对称回滚；租户 ID 仅取自可信上下文；PII 与密钥严禁明文入日志或知识库；补齐安全负测 | [动态开关矩阵](../04-impact/switches-config-matrix.md)、[鉴权回调与加密](../04-impact/auth-crypto-callbacks-config.md)、[E1 生产预检](../04-impact/e1-runtime-card.md) |

## 2. 跨触发器通用交付红线

1. **先证据后结论**：任何关于写手数量、任务启停、老端流量的判断必须标明 `E1` / `E2` / `known_gap`，严禁猜测。
2. **最小必要改造**：严禁借需求顺手重构无关历史代码或堆叠无依据的新抽象层；只修真实风险，不做过度防御。
3. **变更后知识防腐**：凡改动了共享表写手、分布式锁、状态枚举、客户端契约或开关语义，合并主分支前必须同步更新对应 KB 卡片并跑通 `build_proofcore.py --cards-only`、`kb.py validate --strict-size` 与 `kb.py freshness --strict`。
