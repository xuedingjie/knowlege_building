---
name: ddia-evolution-migration
description: Plan schema, API, event, SDK, backfill, rebuild, and rollback changes with compatibility and convergence across mixed versions.
metadata:
  short-description: Data and contract evolution
  version: "0.1.0"
---

# 演进与迁移子 Skill

读取主 Skill 后使用。按 [设计分析维度](../../references/design-lenses.md) H、I，以及 [复杂机制协议推演](../../references/failure-protocols.md) 的任务/流部分展开。

列出所有生产者、消费者、版本、历史数据、序列化格式、库版本和兼容窗口。按“扩展 → 兼容读写 → 回填/重建 → 核对 → 切读/切写 → 延迟收缩”设计；明确每阶段权威源、旧新交错、缺失与非空陈旧值、版本/原值条件、删除和回滚后的新数据处理。

回填不只填 NULL：必须能修复可证明的非空陈旧值，同时不覆盖并发业务写；失败要有可收敛路径。实际编码样本验证缺失/null、未知枚举、单位、数字精度和历史读取；类字段兼容不等于传输字节兼容。

交付兼容矩阵、迁移状态、不可逆点、校验不变量、暂停/恢复和回滚步骤。没有全写入方覆盖、历史事实或在线 DDL 证据时，阻塞相应阶段但继续给出条件化初稿。
