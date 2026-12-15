---
id: impact-shared-resources-locks
layer: L2
kind: impact
title: 共享资源与跨语言分布式锁注册表
domains: [core-domain, platform-runtime]
triggers: [TRG-03]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [共享表, 多仓写手, 分布式锁, Redis, WRONGTYPE, Redisson, SETNX, CAS, 唯一索引]
evidence: policy
updated: 2026-01-01
---

# 共享资源与跨语言分布式锁注册表

> **核心风险**：微服务演进中，最隐蔽的线上事故往往来自「两个仓库各自操作同一张表或同一个 Redis Key，却以为自己是唯一写手」。本卡登记所有跨仓共享表与跨服务/跨语言锁协议，改动前必先用 `kb.py impact --table` / `--lock` 二次核验。

## 1. 跨仓多写手共享表清单（初始化后替换为 ProofCore 实证）

| 表名 | 权威主写服务 | 跨仓旁路写手（含 Job / MQ / Admin） | 唯一并发守卫策略 | 常见冲突风险 |
| --- | --- | --- | --- | --- |
| `orders` | `<order-service>` | `<billing-service>`、`<fulfill-service>`、`<cron-worker>` | 状态机 CAS (`WHERE id=? AND status=?`) + 订单级分布式锁 | 无条件全字段 `UPDATE` 覆盖并发写入的新状态 |
| `ledger_account` | `<billing-service>` | `<reconcile-worker>` | 余额原子增减 (`balance = balance - ? WHERE balance >= ?`) + 幂等流水唯一键 | 先查后算再回写导致并发扣成负余额 |

> **铁律**：禁止多仓对同一主表执行全字段覆盖更新（如 ORM 查出整行后直接 `updateById`），旁路写手必须按最小字段集执行带状态前置条件的 CAS 更新。

## 2. Redis 分布式锁注册表与 `WRONGTYPE` 冲突警示

不同语言/客户端实现的 Redis 锁底层数据结构**完全不兼容**，混用同一 Key 前缀会直接触发 Redis `WRONGTYPE Operation against a key holding the wrong kind of value` 线上大面积报错，或互相锁不住：

| 锁 Key 模式（示例，替换真实 Key） | 所属实体 | 锁持有方（仓库 / 语言 / 客户端） | Redis 数据类型 | TTL 与续期机制 | `WRONGTYPE` 冲突风险 |
| --- | --- | --- | --- | --- | --- |
| `lock:order:{orderId}` | 主单状态变更 | `<order-service>` (Java / Redisson `RLock`) | `HASH`（字段为线程标识，值为重入计数） | 默认 30s + Watchdog 自动续期 | **高危**：若 Go/Python/Node 或 `StringRedisTemplate` 用 `SET NX`（`STRING`）操作同一 Key，必爆 `WRONGTYPE`！ |
| `lock:refund:{refundNo}` | 退款/出款防重 | `<billing-service>` (Go / `SET NX EX` + Lua 解锁) | `STRING`（值为随机 Token） | 固定 15s（无自动续期） | 锁超时后若业务未结束会提前释放，必须配合 DB 唯一索引兜底 |

### 跨语言锁协作 4 条铁律

1. **同实体禁止混用锁类型**：如果一个 Key 已被 Java Redisson (`HASH`) 占用，其他语言服务**禁止**用 `SET NX` (`STRING`) 共用该 Key；要么收口由权威服务提供 RPC 入口统一加锁，要么显式隔离业务锁前缀并下沉到 DB 唯一约束/CAS。
2. **加锁顺序防死锁**：若单次流程需同时锁多实体（如「订单锁 + 账户锁」），全仓必须约定固定加锁顺序（如先账户后订单，或按实体 ID 字典序排序）。
3. **锁释放必须在事务提交之后**：严禁在 `@Transactional` 方法内部释放分布式锁（锁已放、DB 事务未提交，下一线程立刻读到旧快照）。正确顺序：`获取锁 → 开启事务 → 执行并提交事务 → finally 释放锁`。
4. **锁只是并发优化，不是唯一正确性保障**：Redis 主从切换或 GC 停顿均可能造成锁失效，凡涉及资金、扣减、状态终态推进，必须在数据库层有 **Unique Key 或条件 CAS** 作为最终守门员。

## 3. 共享缓存 / MQ Topic / 外部配额登记区（按需扩展）

- **共享缓存 Key**：记录写缓存与删缓存分布在哪些服务，明确采用 `Cache-Aside`（先更新 DB 再删缓存）还是延时双删，防旧值回灌。
- **共享 MQ Topic / Consumer Group**：记录是否存在多个服务用同一 Consumer Group 抢消息，或用不同 Group 重复消费后写同一张表。
- **关联核查**：多仓定时任务扫表冲突见 [多仓任务竞争矩阵](dual-repo-crons-scanners.md)；生产实弹确认见 [E1 生产预检卡](e1-runtime-card.md)。
