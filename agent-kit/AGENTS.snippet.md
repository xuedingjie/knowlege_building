## 工程知识库检索与防漏规则（ProofKB）

> 将本片段粘贴至仓库根目录的 `AGENTS.md` 或 `CLAUDE.md`，并把 `<KB_ROOT>` 与 `<ENGINE_DIR>` 替换为实际路径（如 `docs/kb` 与 `docs/kb/tools`）。

- **唯一渐进式知识库（`<KB_ROOT>/`）**：开展新需求探讨、PRD 评审、架构/技术方案设计、跨仓排雷或故障定位前，**统一从 `<KB_ROOT>/INDEX.md` 起步**，先运行 `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json prd-check "<需求描述>"`（或按需执行 `explore "<主题>" --depth l1/l2/l3` 与 `impact --table/--lock/--enum/--trigger/--repo/--endpoint`），严格按 `L0 → L1 → L2 → L3` 渐进读取命中卡片与 ProofCore 主分支静态索引，**禁止整目录全量扫读**。
- **证据分层与 E1 活度分诊**：严格区分 `E1`（生产只读实证）、`E2`（主分支源码与 ProofCore 索引）、`policy`（工程规范）与 `known_gap`（显式未知边界）。涉及定时任务、动态开关、老客户端兼容或历史旧仓时，必对照 `<KB_ROOT>/04-impact/e1-runtime-card.md` 做 `E1 RUNNING`（实弹）vs `E1 STOPPED`（休眠死口子）分诊；源码默认值、单窗日志 0 命中或历史文档均不能单独充当生产行为证据。
- **高风险变更四锚核验**：改动核心状态机、资金账务、共享表、分布式锁、第三方回调、老端出参或动态开关/权限/多租户前，必须完成四锚核查（全仓写手、跨语言锁协议与 `WRONGTYPE` 防护、定时/MQ 扫描器反向过滤、老端契约兼容），并对命中的 `known_gap` 设开工前补证门禁。
- **变更后反腐闭环**：功能合入主分支、修复 `LIVE-BUG`、变更共享表写手/锁/开关或调整生产任务活度后，同步更新 `<KB_ROOT>/` 对应卡片（严禁写入任何密钥、Token、内网敏感 IP 或真实 PII），并依次执行：
  1. `python <ENGINE_DIR>/build_proofcore.py --config <KB_ROOT>/kb.config.json --cards-only`
  2. `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json validate --strict-size`
  3. `python <ENGINE_DIR>/kb.py --config <KB_ROOT>/kb.config.json freshness --strict`
