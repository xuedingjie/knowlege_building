---
id: impact-change-triggers
layer: L2
kind: impact
title: 变更反向影响触发器矩阵（TRG-01..TRG-06）
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [触发器, 反向影响, 爆炸半径, TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
evidence: policy
updated: 2026-01-01
---

# 变更反向影响触发器矩阵（TRG-01..TRG-06）

> **用法**：每个触发器 `TRG-XX` 对应一类在真实工程中极易"漏改一处、线上炸一片"的高风险变更模式。与 `kb.config.json` 中的 `triggers` 一一对应；初始化团队知识库时，可按业务复杂度扩展至 `TRG-07..TRG-14` 并同步维护本矩阵与 `kb.config.json`。

## 1. 触发器总矩阵

| 触发器 | 触发场景（只要需求/代码触及即激活） | 首选 CLI 反查命令 | 必查 L2/L3 卡片 | 典型漏改事故 |
| --- | --- | --- | --- | --- |
| `TRG-01` | 修改核心状态机、新增枚举值、调整列表/搜索可见性、隐藏/下架业务对象 | `kb.py impact --enum <Enum>` 与 `--table orders` | [核心业务域](../02-domains/core-domain.md)、[示例单轨链路](../03-chains/track-example.md) | 仅隐藏主列表，详情直链/导出/推送仍泄漏；旧 `switch-case` 漏处理新枚举走默认分支 |
| `TRG-02` | 涉及支付、余额、冻结/解冻、部分退款、手续费分摊、尾差处理、账务对账 | `kb.py impact --table ledger_account` | [核心业务域](../02-domains/core-domain.md)、[PRD 盲区探针](../05-playbooks/prd-blindspot-probes.md) | 多端并发超付/超退；分摊尾差丢失 1 分钱致对账永久不平；把渠道 ACK 当作入账成功 |
| `TRG-03` | 多仓同写核心表、新增/复用 Redis 分布式锁、调整定时任务或 MQ 消费者 | `kb.py impact --table <t>` 与 `--lock <prefix>` | [共享资源与锁](shared-resources-locks.md)、[多仓任务竞争](dual-repo-crons-scanners.md) | 跨语言混用 Hash/String 锁爆 `WRONGTYPE`；新老 Job 双扫同一批数据引发重复执行 |
| `TRG-04` | 对接第三方 API、修改 Webhook/异步回调处理、验签、证书或超时重试策略 | `kb.py impact --endpoint <path>` | [鉴权回调与加密](auth-crypto-callbacks-config.md)、[E1 生产预检](e1-runtime-card.md) | 长事务内同步调第三方拖垮连接池；回调超时当失败重试引发双扣；验签被旁路 |
| `TRG-05` | 修改面向 App / H5 / 小程序 / 开放 API 的出参入参、错误码、单位或鉴权头 | `kb.py impact --endpoint <api>` | [老客户端兼容契约](client-contracts.md)、[术语消歧](../01-glossary/README.md) | 整型改浮点/分改元、删除旧字段、新增必填参数导致线上老版本客户端白屏或崩溃 |
| `TRG-06` | 修改动态开关、灰度切流配置、接口权限校验、PII 加解密或多租户隔离条件 | `kb.py impact --trigger TRG-06` | [动态开关矩阵](switches-config-matrix.md)、[鉴权回调与加密](auth-crypto-callbacks-config.md) | 改了配置中心值但服务静态注入未生效；新接口漏加租户条件或权限注解致越权 |

## 2. 触发器联动升级规则

当一次需求同时命中 **>= 2 个触发器** 时，风险呈乘法放大，必须升级评审深度：

1. **`TRG-01` + `TRG-03`**：改状态机且存在多仓写手/定时扫表 → 必须查清所有旁路写手与扫描 SQL 的 `WHERE status IN (...)` 条件，确认是否漏过滤新状态。
2. **`TRG-02` + `TRG-04`**：改账务且涉及外部异步回调 → 必须同时设计「幂等唯一键 + 查单补偿任务 + 人工挂账/对账口径」，且严禁在 DB 事务内调用外部 RPC。
3. **`TRG-01` + `TRG-05`**：改状态枚举且面向客户端展示 → 必须核对老版本客户端对未知枚举值的兜底逻辑，禁止下发老端无法解析的新状态码。
4. **`TRG-03` + `TRG-06`**：切流开关控制多仓定时任务 → 必须先查 [E1 生产预检卡](e1-runtime-card.md) 确认生产真实运行态，并设计可逆灰度回滚方案。

## 3. 扩展新触发器的维护规范

当团队发现某类跨仓盲区在盲审或线上反复出现（>= 2 次）时，新增 `TRG-XX` 并同步完成 4 处更新：
1. 在 `kb.config.json` 的 `triggers` 中登记 `title`、`domains`、`tables`、`locks`、`aliases`；
2. 在本卡补充一行触发规则；
3. 在命中的 `02-domains/*.md` 的 Frontmatter 与正文中同步添加该 `TRG-XX`（保持域卡双向一致）；
4. 在 [工程红线路由表](../05-playbooks/redline-router.md) 登记对应的防御红线。
