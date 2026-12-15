---
id: acme-impact-known-gaps
layer: L2
kind: impact
title: 已知盲区与未克隆服务注册表（known_gap）
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-04]
tables: [orders, refund_record]
locks: []
repos: []
keywords: [known_gap, 盲区, 未克隆, risk-gateway-prod, 风控网关, 外部服务]
evidence: runtime_verified
updated: 2026-01-15
---

# 已知盲区与未克隆服务注册表（known_gap）

本卡显式声明当前工作区未覆盖的运行态服务与能力边界，防止 AI 代理把“工作区里搜不到”误判为“线上不存在”。

## 1. 未克隆运行态仓库（`uncloned_known_gap`）

| 服务名 | 类别 / 语言 | 说明 | 开工前必做动作 |
| --- | --- | --- | --- |
| `risk-gateway-prod` | `backend` / `java` | 生产环境独立反欺诈风控网关，在退款与高额钱包入账前进行实时规则拦截；源码未克隆在当前工作区 | 改动部分退款阈值、拆单退款或重试流程前，先向风控负责人或只读 E1 配置库核对规则（`TRG-01`、`TRG-04`） |

## 2. 确证不存在的能力边界（`capability_known_gap`）

- **`external-fraud-gateway` 源码本地不可见**：ProofCore 静态扫描不会输出 `risk-gateway-prod` 内部写表与锁，但任何涉及退款风控/反欺诈/大额部分退款的需求都必须将 `risk-gateway-prod` 纳入联调与灰度核验清单（`TRG-01`、`TRG-04`）。
- **无自动跨服务分布式事务框架（无 Seata / TCC）**：`acme-order-java` 与 `acme-billing-go` 间仅依赖 HTTP Feign 同步调用，跨服务一致性必须靠幂等键 + 对账补偿保证。
