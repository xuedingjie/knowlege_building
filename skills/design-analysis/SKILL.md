---
name: design-analysis
description: Compatibility alias for engineering-change. Use engineering-change for full-lifecycle routing, risk tiering, discovery, blind review, and handoff across prd-analysis, ddia-data-design, and change-verification.
---

# 兼容入口：请直接使用 `engineering-change`

原需求分析与技术设计路由地图已原位升级为全周期入口 [engineering-change](../engineering-change/SKILL.md)（包含 T1/T2/T3 风险分档、Discovery 与可变性前置评估、Markdown 串联单、三道自动完全盲审协议与实现后验证路由）。

- 收到涵盖需求、技术设计、跨仓改造或变更验收的请求时，直接读取并执行 [../engineering-change/SKILL.md](../engineering-change/SKILL.md)。
- 若用户明确单点调用，仍可直达 [prd-analysis](../prd-analysis/SKILL.md)、[ddia-data-design](../ddia-data-design/SKILL.md) 或 [change-verification](../change-verification/SKILL.md)。
