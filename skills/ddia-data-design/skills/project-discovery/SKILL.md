---
name: ddia-project-discovery
description: Investigate an unfamiliar repository or cross-service design before technical decisions; map real entrypoints, data ownership, runtime topology, and evidence conflicts.
metadata:
  short-description: Project evidence and topology discovery
  version: "0.1.0"
---

# 项目取证子 Skill

读取主 Skill 后使用。详细方法见 [项目取证与证据裁决](../../references/project-investigation.md)。

执行顺序：固定需求版本、仓库/分支/本地变更和目标环境；从一个必要业务动作追入口、身份/租户、对象映射、权威读写、其他写入方、结果读取和反向动作；只补会改变决定的 Schema、配置、部署和指标证据。

每条关键事实记录来源位置、版本/分支、环境/租户和适用时间，并标记事实、推断、假设或待验证。不同环境和时间的事实不得拼接；冲突先查范围，不能裁决就给条件化方案和 Q-*。语义检索未命中只代表所查范围未发现。

复用本地资料、旧设计或会话知识时，按 [知识维护](../knowledge-maintenance/SKILL.md) 检查现行入口、适用范围和断言状态；发现失真先隔离受影响断言，再修主文档和引用。存在多个调用方贡献时按相同主题与证据范围融合，不能把Git无冲突当成业务结论一致。

已接入知识Git的项目先检查回读结果及 `.ddia/knowledge-inbox/SOURCES.json`（旧单目标配置为CURRENT.json），逐来源检查成功状态，再按主题选择贡献并定位证据。正式知识只回读配置范围下的canonical，既有项目主文档须有明确映射。没有成功回读时说明新鲜度受限；本地旧快照或空检索不能证明远端没有资料。

交付事实地图、最短证据路径、已确认/未确认清单、对主方向的影响及下一项最有判别力的调查。不为“找到代码”而声明生产已部署，不输出凭证、客户数据或完整专有代码。
