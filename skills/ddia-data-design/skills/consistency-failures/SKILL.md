---
name: ddia-consistency-failures
description: Design and review transaction, concurrency, replication, cache, messaging, external side-effect, and recovery semantics through concrete failure histories.
metadata:
  short-description: Consistency and failure protocol reasoning
  version: "0.1.0"
---

# 一致性与故障协议子 Skill

读取主 Skill 后使用。复杂机制按 [复杂机制协议推演](../../references/failure-protocols.md) 和 [设计分析维度](../../references/design-lenses.md) B、C、E、F 小节展开。

为每条不变量写“身份 → 前置事实 → 权威裁决 → 持久提交 → 对外完成 → 失败/未知 → 恢复终点”。用并发操作历史和崩溃断点反证；明确受影响行数、版本、幂等范围、重试预算、租约/栅栏和人工终点。

多副本场景说明写权限、实时/因果/快照要求、旧节点隔离和切换丢失边界；缓存/投影区分写入确认、查询可见和用户读到；外部调用区分未执行、执行后响应丢失和仍在继续。没有协议证据时不声称恰好一次、零丢失或自动补偿。

交付成功/失败时序、恢复动作、可观测信号和验证注入点。若业务约束与分区可用性冲突，保留产品决策，不用技术术语掩盖冲突。
