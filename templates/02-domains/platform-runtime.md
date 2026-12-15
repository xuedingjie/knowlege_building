---
id: domain-platform-runtime
layer: L1
kind: domain
title: 平台与运行态域路由卡
domains: [platform-runtime]
triggers: [TRG-03, TRG-04, TRG-05, TRG-06]
tables: []
locks: []
repos: []
keywords: [平台运行态, 分布式锁, 定时任务, 回调验签, 客户端协议, 动态开关, 权限, 加解密, 多租户]
evidence: policy
updated: 2026-01-01
---

# 平台与运行态域路由卡

> **定位**：汇总横切所有业务域的运行时基础设施边界——跨仓并发锁、多仓定时任务/MQ 竞争、外部回调网关、跨端协议兼容、动态配置开关、权限与多租户隔离。凡跨服务改动，必须同时检查本卡命中的横切影响面。

## 1. 域职责与横切边界

- **并发与异步运行态**：跨语言/跨服务分布式锁命名空间与数据结构协议、定时调度器分片与多仓扫表去重、MQ 死信与重试退避。
- **外部接入与边界安全**：Webhook/回调验签与重放防护、公网入口鉴权、敏感字段（PII/凭证）加解密与日志脱敏、多租户上下文透传。
- **配置与跨端演进**：配置中心动态开关热刷新机制、灰度/切流日期边界、老客户端版本兼容与灰度回滚安全。

## 2. 高风险触发器与下钻路由

| 触发器 | 典型横切风险 | 必读 L2/L3 卡片 |
| --- | --- | --- |
| `TRG-03` | 两服务共用同一 Redis Key 前缀但数据结构不一致（Hash vs String 引发 `WRONGTYPE`）；新老定时任务同时扫同一批待处理数据 | [共享资源与锁注册表](../04-impact/shared-resources-locks.md)、[多仓任务竞争矩阵](../04-impact/dual-repo-crons-scanners.md) |
| `TRG-04` | 第三方回调验签绕过、回调明文日志泄密、超时重试引发重复入账、证书/密钥轮换中断 | [鉴权回调与加密边界](../04-impact/auth-crypto-callbacks-config.md)、[变更触发器矩阵](../04-impact/change-triggers.md) |
| `TRG-05` | 网关/BFF 改变 JSON 字段类型（String/Number、分/元）、删除旧字段、变更鉴权 Token 协议导致老 App/H5 白屏或掉登 | [老客户端兼容契约](../04-impact/client-contracts.md) |
| `TRG-06` | 修改动态开关却依赖 `@Value` 静态注入未热生效；新增接口漏租户条件/越权校验；日志或告警打印明文密钥/身份证/手机号 | [动态开关与配置矩阵](../04-impact/switches-config-matrix.md)、[鉴权回调与加密边界](../04-impact/auth-crypto-callbacks-config.md) |

## 3. 平台级运行态不变量

1. **锁协议全仓一致**：同一业务实体的分布式锁，若存在 Java（如 Redisson Hash）/ Go / Python / Node.js 混写，必须在 [共享资源与锁注册表](../04-impact/shared-resources-locks.md) 显式登记 Key 格式、Redis 数据类型（`HASH` / `STRING`）与 TTL 续期方式，严禁混用触发 `WRONGTYPE`（`TRG-03`）。
2. **源码配置 ≠ 生产配置**：仓库中 `application.yml` / `.env` / 常量默认值只属 `E2` 证据；任何调度任务是否开启、某通道是否切流、某开关当前真值，必须以 [E1 生产预检卡](../04-impact/e1-runtime-card.md) 为准（`TRG-03`、`TRG-06`）。
3. **边界先验签鉴权再落库**：公网回调与对外 API 必须先完成签名/时间戳/租户/权限校验，再进入业务逻辑与写库；异常路径不得吞错或向调用方回显内部栈信息（`TRG-04`、`TRG-06`）。
4. **跨端兼容默认向后**：面向存量老客户端的接口禁止破坏性改名、改类型或收紧必填校验；协议升级必须带版本号或灰度兼容窗口（`TRG-05`）。

## 4. 开工前必查清单

- 涉及定时任务、MQ 消费者或开关切换：先核对 [E1 生产预检卡](../04-impact/e1-runtime-card.md) 与 [动态开关与配置矩阵](../04-impact/switches-config-matrix.md)。
- 涉及未克隆基础设施仓库或无只读权限的云资源：先登记并对照 [已知盲区注册表](../04-impact/known-gaps.md)，在方案中列出上线前补证门禁。
- 涉及安全/权限/回调/多租户：提交前必跑 [技术方案必覆检查项](../05-playbooks/tech-design-mustcovers.md) 中的安全负向测试清单。
