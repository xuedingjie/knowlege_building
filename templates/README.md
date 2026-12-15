---
id: kb-readme
layer: L0
kind: entry
title: ProofKB 渐进式工程知识库使用手册
domains: [core-domain, platform-runtime]
triggers: [TRG-01, TRG-02, TRG-03, TRG-04, TRG-05, TRG-06]
tables: []
locks: []
repos: []
keywords: [proofkb, 使用手册, L0, L1, L2, L3, 证据分层, E1, E2, known_gap, CLI]
evidence: policy
updated: 2026-01-01
---

# ProofKB 渐进式工程知识库使用手册

本目录是项目的唯一渐进式工程知识库（Progressive Engineering Knowledge Base）。目标是在**需求评审、PRD 盲区探测、技术方案设计与跨仓变更排雷**前，用极少上下文命中真实代码事实、共享资源与线上活度，避免把"文档猜测"或"休眠死口子"当成生产真相。

> 快速总导航入口见 [INDEX.md](INDEX.md)；具体业务域与影响面卡片按需从 L0 逐层下钻，禁止整目录全量预读。

## 1. L0 → L3 渐进披露架构

| 层级 | 目录 / 文件 | 核心职责 | 典型加载时机 | 单卡建议上限 |
| --- | --- | --- | --- | --- |
| `L0` | `INDEX.md` / `README.md` | 总导航、阅读协议、CLI 速查与证据规范 | 每次进入 KB 的唯一起点 | <= 220 行 |
| `L1` | `01-glossary/`、`02-domains/` | 歧义词与字段反转消歧、业务域路由与高风险触发器映射 | 需求定界与识别命中域 | <= 220 行 |
| `L2` | `03-chains/`、`04-impact/`（除 E1 与雷区外） | 单轨全链路、反向影响触发器、共享表/锁、客户端契约、任务竞争、开关与已知盲区 | 方案设计与跨仓影响面评估 | <= 260 行 |
| `L3` | `04-impact/e1-runtime-card.md`、`04-impact/landmines/`、`05-playbooks/` | E1 生产活度预检、历史雷区（`LIVE-BUG` vs `LATENT-TRAP`）与 PRD/技设防漏剧本 | 高风险改动、排雷与开工前核验 | <= 260 行 |

## 2. 常用 CLI 速查（ProofKB Engine）

以下示例假设你在 KB 根目录运行（若引擎位于其他目录，替换 `engine/kb.py` 为实际路径，并传入 `--config kb.config.json`）：

```bash
# 1. 新需求/PRD 一键盲区探测（输出 6 段式对齐卡）
python engine/kb.py --config kb.config.json prd-check "修改订单状态机并新增退款异步回调"

# 2. 渐进探索主题（按需限制深度 l1 / l2 / l3 / all）
python engine/kb.py --config kb.config.json explore "orders 分布式锁" --depth l2

# 3. 反向影响面与爆炸半径反查（表 / 锁 / 触发器 / 仓库 / 接口 / 枚举）
python engine/kb.py --config kb.config.json impact --table orders
python engine/kb.py --config kb.config.json impact --lock "lock:order:"
python engine/kb.py --config kb.config.json impact --trigger TRG-03
python engine/kb.py --config kb.config.json impact --repo order-service
python engine/kb.py --config kb.config.json impact --endpoint "/api/v1/orders"
python engine/kb.py --config kb.config.json impact --enum OrderStatusEnum

# 4. 增量更新卡片索引或全量重建 ProofCore SQLite
python engine/build_proofcore.py --config kb.config.json --cards-only
python engine/build_proofcore.py --config kb.config.json

# 5. 确定性门禁校验（Schema / 行数上限 / 表格列数 / 链接 / 孤岛 / 触发器一致）与源码新鲜度
python engine/kb.py --config kb.config.json validate --strict-size
python engine/kb.py --config kb.config.json freshness --strict
```

## 3. 证据分层纪律（强约束）

每张卡片与每条高风险断言必须明确区分证据等级，**严禁用源码默认值或文档推论冒充生产运行态**：

| 证据标识 | 含义 | 允许支撑的结论 | 典型反例（禁止越级） |
| --- | --- | --- | --- |
| `E1` | 生产只读实证（配置中心实时值、作业调度运行态、生产库只读统计、日志检索结果） | 判定开关当前值、任务处于 `RUNNING` 还是 `STOPPED`、老版本流量是否存活 | 不可仅凭单时间窗日志 0 命中就断言"无调用"（见 [E1 生产预检卡](04-impact/e1-runtime-card.md)） |
| `E2` | 活跃仓主分支（如 `origin/master`）源码与 ProofCore 静态索引实证 | 证明代码路径、写手分布、锁协议、SQL 表结构、状态机分支存在 | 源码存在某 Job 或默认值 `true`，不等于生产当前正在跑或处于开启态 |
| `policy` | 团队工程规范、操作 SOP、防漏剧本与契约约定 | 规定研发评审步骤、门禁标准与维护闭环 | 不能替代实际代码/生产核查结果 |
| `known_gap` | 经核实超出当前可视边界的明确盲区（未克隆仓、无只读权限、全仓确无此能力） | 显式阻断猜测、提示开工前人工补证或立项新建 | 禁止把 `known_gap` 静默省略或用"应该有"敷衍过去 |

## 4. 卡片编写与反腐铁律

1. **Frontmatter 必填齐全**：每张卡必须包含 `id`、`layer`、`kind`、`title`、`domains`、`triggers`、`tables`、`locks`、`repos`、`keywords`、`evidence`、`updated`；列表字段统一 YAML 数组，业务仓源码卡完成基线化后在 `repos` 绑定 `repo@<12位SHA>`。
2. **克制篇幅，拒绝巨无霸文档**：单卡控制在 `220` 行内（硬门禁 `max_card_lines: 260`），超限即按领域/单轨拆卡并在 [INDEX.md](INDEX.md) 建立索引。
3. **域卡触发器双向一致**：`02-domains/*.md` 的 Frontmatter `triggers` 集合必须与正文出现的 `TRG-XX` 完全一致。
4. **雷区必须双标记与全索引**：`04-impact/landmines/` 下每条 `LM-*` 必须带 `LIVE-BUG` 或 `LATENT-TRAP` 与行内 `TRG-XX`，并 100% 登记在 [雷区总索引](04-impact/landmines/README.md)。
5. **改完必跑门禁**：任何卡片新增或修改后，必须依次运行 `build_proofcore.py --cards-only`、`kb.py validate --strict-size` 与 `kb.py freshness --strict`。
