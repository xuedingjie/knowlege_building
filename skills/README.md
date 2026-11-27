# Skills

| Skill | 什么时候用 |
|---|---|
| [engineering-change](engineering-change/SKILL.md) | 任何新需求、重构或改 bug 的起点：风险分档、Discovery、可变性评估、串联单、三道盲审、路由 |
| [prd-analysis](prd-analysis/SKILL.md) | 分析需求、补全业务规则、评审 PRD |
| [ddia-data-design](ddia-data-design/SKILL.md) | 技术方案、架构评审、开发设计与交接（含架构选型、一致性与故障、演进迁移、负载建模等子 Skill） |
| [change-verification](change-verification/SKILL.md) | 代码改完后：diff 门禁、关口 3 盲审、分层可执行验证、失败归因、交付收口、知识沉淀 |
| [design-analysis](design-analysis/SKILL.md) | 兼容别名，转到 `engineering-change` |

## 安装

把需要的目录复制到 Agent 工具的技能目录，保留内部结构：

- 项目级：`<工作区>/.agents/skills/` 或 `<工作区>/.claude/skills/`（按所用工具的发现路径）
- 用户级：`~/.claude/skills/`、`~/.codex/skills/` 等

依赖关系：

- `engineering-change` 依赖同级的 `prd-analysis`、`ddia-data-design`、`change-verification`；`design-analysis` 依赖 `engineering-change`。
- `engineering-change`、`change-verification` 引用的 `docs/...`、`tools/...` 都是**工作区相对路径**，需要工作区里有知识库骨架（`kb-skeleton/docs`）和门禁脚本（`tools/`）。
- `prd-analysis`、`ddia-data-design` 可以单独安装使用。

## ddia-data-design 的会话知识留存 hooks

`ddia-data-design/hooks/` 带一套可选的会话知识留存工具（安装器、启动器、Git 同步、回读），说明见 [hooks/README.md](ddia-data-design/hooks/README.md)。

发布时 `distribution-defaults.json` 里的远端是占位符。使用前改成你自己的**私有**知识仓库。会话里提炼的业务知识通常属于所在公司，不要同步到公开仓库。

## 调用示例

```text
使用 engineering-change。需求：<一句话或 PRD 路径>。
先静默预查知识库和各仓默认分支，给我半屏对齐卡和档位。
```

```text
使用 change-verification。仓库 <路径>，base origin/master，head <分支>。
需求与设计：<路径>。跑 diff 门禁、关口 3 盲审和对应档位的验证，最后做知识沉淀。
```
