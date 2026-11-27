# 知识库骨架

复制到新工作区后使用：

```text
<工作区>/
  AGENTS.md        ← kb-skeleton/AGENTS.md
  (~/.gemini/GEMINI.md ← kb-skeleton/GEMINI.md，用 Gemini/agy 时)
  docs/            ← kb-skeleton/docs/
  tools/           ← 本仓库 tools/
  code_repository/ ← 各业务仓只读 clone
```

复制后先做三件事：

1. 改写 `AGENTS.md` 和 `docs/20-项目与系统导航/项目基础档案.md` 里的占位内容（项目名、仓库标识、默认分支、可用环境）。
2. 把 `docs/20-项目与系统导航/业务域/示例业务域.md` 按实际业务拆成 6–10 个域索引，删掉示例正文 `docs/30-事实基线与研究/10-事实基线/示例主题/示例场景.md` 或改写成第一篇真实正文。
3. 运行 `python tools/engineering-change/check_kb_sync.py`，确认骨架状态通过。

之后按 [从零建库流程](../playbook/05-从零建库流程.md) 推进。

骨架里每个目录 README 写了一句话职责和应放/不应放，可以按项目改，但建议保留编号和三级阅读路径，因为 Skill 和脚本按这个布局查找。
