---
id: impact-dual-repo-crons-scanners
layer: L2
kind: impact
title: 多仓定时任务与异步扫描竞争矩阵
domains: [core-domain, platform-runtime]
triggers: [TRG-03]
tables: [orders, ledger_account]
locks: []
repos: []
keywords: [定时任务, Cron, XXL-JOB, 扫描器, MQ, 异步竞争, 双扫, RUNNING, STOPPED]
evidence: policy
updated: 2026-01-01
---

# 多仓定时任务与异步扫描竞争矩阵

> **核心陷阱**：代码仓库里经常残留"已停用但未删代码的老定时任务"，同时也常存在"新老两个仓库各自跑一个扫表任务，却扫到同一批业务单据"。**本卡强制同时记录 E2 源码位置与 E1 生产活度，杜绝修死口子或漏防真并发。**

## 1. 活度状态定义（与 E1 预检口径统一）

- `E1 RUNNING`：调度中心/K8s CronJob/MQ 消费者在生产环境处于运行态且有持续执行记录（**实弹**，改动必须重点防护）。
- `E1 STOPPED`：生产调度配置为暂停/禁用，或服务副本数为 0（**休眠死口子**；改动时无需为其堆叠复杂新逻辑，但严禁随手误启）。
- `NOT_CONFIGURED`：源码存在注解/Handler，但生产调度平台未注册任何任务实例。
- `UNVERIFIED (known_gap)`：尚无生产调度只读核实证据，开工前必须人工补证（见 [E1 生产预检卡](e1-runtime-card.md)）。

## 2. 多仓扫表与异步任务竞争台账（初始化后替换为真实任务）

| 扫描目标表 | 任务 / 消费者名称 | 所属仓库与入口（E2 实证） | 扫描条件摘要（`WHERE`） | 写入副作用 | 分布式锁 / 分片方式 | E1 生产状态 |
| --- | --- | --- | --- | --- | --- | --- |
| `orders` | `<orderTimeoutCloseJob>`（示例） | `<order-service>:OrderCloseJob` | `status = CREATED AND expire_at < NOW()` | 更新状态为 `CLOSED`、释放库存 | 分片 + `lock:order:{id}` | `UNVERIFIED (known_gap)` |
| `orders` | `<legacyOrderCloseJob>`（示例） | `<legacy-worker>:LegacyCloseTask` | `status = CREATED AND created_at < ...` | 同上（**高危双扫候选**） | 无锁直接批量更新 | `UNVERIFIED (known_gap)` |
| `ledger_account` | `<payQueryReconcileJob>`（示例） | `<billing-service>:PayReconcileJob` | `pay_status = PROCESSING` | 查外部通道并推进记账 | 幂等流水号 UK + 状态 CAS | `UNVERIFIED (known_gap)` |

## 3. 定时任务与 MQ 消费者的 5 条防事故红线

1. **新轨道上线必查全部 `E1 RUNNING` 扫表 SQL**：
   - 凡往共用主表插入新类型/新状态记录，必须逐一核对上表所有 `E1 RUNNING` 扫描器的 `WHERE` 条件，确认是否需要加反向过滤（`biz_type != ...`），防止老 Job 误杀新数据。
2. **禁止裸扫全表与无上限批次**：
   - 扫表 SQL 必须命中索引、带 `LIMIT` 批次上限与游标推进（如 `WHERE id > :lastId ORDER BY id LIMIT 500`），避免单次异常卡死或拖垮主库。
3. **MQ 消费与定时补偿必须双向幂等**：
   - 任何既有实时 MQ 消费又有定时扫表兜底的链路，两条路径会天然并发撞车，必须共用同一份状态机 CAS 守卫与幂等键，并遵循 [共享资源与锁注册表](shared-resources-locks.md)。
4. **严禁无保护重启 `E1 STOPPED` 老任务**：
   - 历史停运任务若长期积压未过滤存量数据，一旦误恢复运行会在几分钟内扫爆历史订单或触发大面积误发通知/误扣款。
5. **死信、重试上限与人工接管**：
   - 异步任务连续失败达到阈值后必须降级转人工告警队列，禁止无限死循环重试打满外部通道配额或数据库 CPU。
