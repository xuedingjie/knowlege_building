---
name: ddia-workload-modeling
description: Model access patterns, workload, capacity, hotspots, and physical storage costs before choosing indexes, caches, projections, queues, or compute resources.
metadata:
  short-description: Workload and capacity reasoning
  version: "0.1.0"
---

# 工作负载建模子 Skill

读取主 Skill 后使用。按 [设计分析维度](../../references/design-lenses.md) 的 A、D、G 小节展开，按需参考 [PRD 到设计](../../references/prd-to-design.md)。

先列查询/写入/任务的谓词、排序、分页、聚合粒度、数据量、增长、热点和调用扇出，再分别估算持续率、短峰积压、连接/线程、内存、磁盘、网络、索引及后台维护代价。通过率和平均值不能代表绝对负载或尾延迟。

只在候选胜负需要时比较 B-tree/LSM/列存、缓存/投影、同步/异步、批量/流处理和计算扩容。写出每个候选依赖的实际证据、故障行为、维护成本、退出条件和最小测量集；未知规模使用变量或情景假设，不能编造阈值。

交付一条推荐主路径、一个可解释的资源预算和使方案失效的可测条件。短峰超过处理率时计算积压及恢复时间；持续率不足时才判定长期不稳定。

需要形成技术选型时接入 [架构选型](../architecture-selection/SKILL.md)，由成熟机制映射候选产品，说明现有方案与最有竞争力的替代各自适配边界。不能只描述瓶颈却不给推荐，也不能只因缺少精确压测就回避有充分原理和项目依据的方向判断。
