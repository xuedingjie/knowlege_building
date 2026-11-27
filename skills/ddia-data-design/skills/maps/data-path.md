# 数据路径与效率地图

查询慢、规模、QPS、CPU、内存、热点、批量或长期任务时加载。先用 `../workload-modeling/SKILL.md`；有缓存、搜索、投影、消息或流时追加 `../consistency-failures/SKILL.md`；有导出、回填或调度时按需读取 `failure-protocols.md`。没有瓶颈证据不先选组件。

需要选定架构、框架或中间件时进入 [成熟方案选型](../architecture-selection/SKILL.md)：查询和吞吐并非唯一触发，业务一致性、演进和交付约束也可以构成引入机制的依据。现状无法满足时主动比较成熟替代，给明确推荐。
