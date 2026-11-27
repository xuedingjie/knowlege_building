# 成熟方案能力地图

先按实际问题选一到数个机制族，再调查具体版本和部署。本表中的产品是代表性候选，非穷举、排名或“当前最流行”认证；开源/托管、厂商、语言不预先固定。无对应约束不用逐行作答。

| 需求或证据 | 应比较的原理与机制 | 代表性实现或资料入口 | 核心判定 |
|---|---|---|---|
| 业务模块多、规则变化、外部供应商更换 | 模块化单体、领域边界、分层/六边形、DDD；需要独立发布/隔离才比较微服务 | [Spring Modulith](https://spring.io/projects/spring-modulith)、项目现有模块体系 | 团队与发布边界、跨域事务和调用代价；DDD 不等于微服务 |
| 读写模型或复杂查询不同 | CQRS 的职责分离、规范化/冗余、物化视图 | [Azure 架构模式](https://learn.microsoft.com/en-us/azure/architecture/patterns/)及数据库视图能力 | 是否需要独立存储；CQRS 不要求事件溯源，增加读模型需新鲜度/重建边界 |
| 事务事实、并发约束、精确数值 | 关系模型、唯一约束、隔离/锁/MVCC、可串行化或条件写 | [PostgreSQL 文档](https://www.postgresql.org/docs/)、[MySQL 文档](https://dev.mysql.com/doc/) | 不变量落点、实际隔离行为、索引与热点；框架事务不覆盖任意远端 |
| 热点读取、短期状态、访问时效 | cache-aside、读穿透/写穿透等策略、本地与共享缓存、预计算 | [Redis 文档](https://redis.io/docs/latest/)、项目已有本地缓存库 | 可接受旧值、失效/回填竞争、淘汰/持久化和多实例；原子命令不等于业务原子提交 |
| 全文、相关性、多维筛选 | 倒排索引、分词、搜索读模型 | [Elasticsearch 文档](https://www.elastic.co/docs)、[OpenSearch 文档](https://docs.opensearch.org/) | 查询质量、租户过滤、同步可见性、增量/删除与重建；先验证已有引擎或数据库搜索能力 |
| 可靠异步、削峰、多个消费者 | 日志/消息队列、分区顺序、消费组、Outbox/CDC | [Kafka](https://kafka.apache.org/documentation/)、[RabbitMQ](https://www.rabbitmq.com/docs)、[Pulsar](https://pulsar.apache.org/docs/)、[Debezium](https://debezium.io/documentation/) | 传输/确认/保留语义、积压、毒事件和恢复；异步不能消除长期容量不足 |
| 多步骤跨服务流程、外部调用、人工等待 | Saga、状态机、持久工作流、补偿、持久执行 | [Temporal 文档](https://docs.temporal.io/)、[Camunda 文档](https://docs.camunda.io/)、现有流程平台 | SDK/协议、执行历史、升级/重放、不可逆步骤；工作流引擎不保证外部副作用自动恰好一次 |
| 定时/未来计划、大批导入导出 | 有界批处理、持久计划、分片调度、检查点、数据管道 | [Spring Batch](https://spring.io/projects/spring-batch)、[Airflow](https://airflow.apache.org/docs/)、既有调度器 | 调度、持久步骤与数据处理职责不同，不能互当替代；任务窗口、领取、取消、内存和恢复 |
| 实时联接、窗口、事件时间统计 | 有状态流计算、事件时间/水位、检查点、增量更新 | [Flink](https://nightlies.apache.org/flink/flink-docs-stable/)、[Kafka Streams](https://kafka.apache.org/documentation/streams/) | 源完整性、迟到、状态容量/保留、输出与检查点协调 |
| 大范围历史聚合、分析扫描 | 列式存储、OLAP、预聚合、湖仓与 OLTP 隔离 | [ClickHouse](https://clickhouse.com/docs)、[Apache Doris](https://doris.apache.org/docs/)、[Trino](https://trino.io/docs/current/) | 存储与查询引擎职责、历史口径、新鲜度、成本；不能凭行数选架构 |
| 分区扩展、协调、地域容灾 | 分区路由、共识、权威写区、复制与冲突处理 | [etcd](https://etcd.io/docs/)、目标数据库/托管平台的复制文档 | 不把协调服务当业务数据库；切换隔离、成员/确认配置、RPO/RTO 与全局约束 |
| 下游超时/限额、故障扩散、可观测性 | deadline、重试预算、bulkhead、circuit breaker、背压、链路追踪 | [Resilience4j](https://resilience4j.readme.io/docs)、[OpenTelemetry](https://opentelemetry.io/docs/)、现有运行平台 | 端到端预算、多层重试放大、依赖容量与业务降级；监控数据必须对应真正结果 |

这些链接是官方资料发现入口，页面存在不证明当前版本支持某保证。遇到安全、兼容、许可证、活跃维护、托管限制或已弃用特性，查目标版本及官方变更记录；无法联网时说明未核验，而不是称为当前官方结论。

设计模式继续参考 [Refactoring Guru](https://refactoringguru.cn/design-patterns)。选择的依据是变化轴和责任边界；模式负责组织代码，不替代事务、持久化和分布式协议。问题不在表中时，从其约束映射机制并查同类成熟系统，不硬套最近的名词。
