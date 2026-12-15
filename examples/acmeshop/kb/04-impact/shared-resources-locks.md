---
id: acme-impact-shared-locks
layer: L2
kind: impact
title: 共享资源与跨语言分布式锁注册表
domains: [orders, payments-wallet, promotions]
triggers: [TRG-01, TRG-02, TRG-03]
tables: [orders, wallet_account, refund_record, user_coupon]
locks: [wallet_balance_lock_]
repos: []
keywords: [共享表, 分布式锁, wallet_balance_lock_, WRONGTYPE, Redisson, SetNX, wallet_account]
evidence: code_verified
updated: 2026-01-15
---

# 共享资源与跨语言分布式锁注册表

## 1. 跨语言共享表写手矩阵（ProofCore 实证）

| 表名 | 写入仓库与位置 | 写入语义 | 风险等级 |
| --- | --- | --- | --- |
| `wallet_account` | `acme-order-java` (`OrderRefundService.java`) | `UPDATE` 扣减返现 | **P0（三语言并发直写）** |
| `wallet_account` | `acme-billing-go` (`refund_service.go`) | `UPDATE` 退款入账 | **P0（三语言并发直写）** |
| `wallet_account` | `acme-promo-py` (`coupon_worker.py`) | `UPDATE` 退券扣回返现 / 休眠任务补发 | **P0（无锁旁路直写）** |
| `orders` | `acme-order-java` (`OrderRefundService.java`、`OrderAutoCancelJob.java`) | 部分退款更新与超时关单 | P1（单仓双入口） |
| `refund_record` | `acme-billing-go` (`refund_service.go`) | `INSERT` 退款流水 | P1（缺幂等键） |
| `user_coupon` | `acme-promo-py` (`coupon_worker.py`) | 退券回滚与夜间过期批处理 | P2（有效期竞态） |

## 2. 分布式锁协议与 `WRONGTYPE` 冲突警示

| 锁 Key 前缀 | 持锁仓库 | 代码位置 | 底层 Redis 协议 | 冲突结论 |
| --- | --- | --- | --- | --- |
| `wallet_balance_lock_` | `acme-order-java` | `OrderRefundService.java` (`redissonClient.getLock`) | `redisson_hash`（Redis Hash） | **P0 `WRONGTYPE` 冲突 (`LM-COM-01`)** |
| `wallet_balance_lock_` | `acme-billing-go` | `refund_service.go` (`redisClient.SetNX`) | `redis_string_setnx`（Redis String） | **P0 `WRONGTYPE` 冲突 (`LM-COM-01`)** |

### 冲突机理与整改要求

- Java 侧 Redisson `RLock` 在 Redis 中对 `wallet_balance_lock_<userId>` 写入 **Hash** 结构（存储线程标识与重入计数）；
- Go 侧 `redisClient.SetNX` 在同一 Redis 实例对完全相同的 Key 写入 **String** 结构；
- 当 `acme-order-java` 持锁期间通过 Feign 调用 `acme-billing-go`，或两路退款并发命中同一 `userId` 时，Redis 立即返回 `WRONGTYPE Operation against a key holding the wrong kind of value`，同时导致跨服务互斥失效。
- **整改收敛方案**：统一将 `wallet_account` 写权收敛至 `acme-billing-go` 单写手接口（或双方统一使用标准 Lua String 锁 + 独立 `owner_token` 释放），严禁 Java 与 Python 旁路直写 `wallet_account`。
