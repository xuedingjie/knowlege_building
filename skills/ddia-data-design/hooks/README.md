# 会话留存与项目知识同步 hooks

本包提供可运行的安装器、会话启动器、事件处理脚本与 Git 同步工具。调用 Agent 在会话内提取有用的业务、部署、架构、数据口径和项目知识，退出前保存本地可读文档；向分发配置里指定的知识 Git 仓库发布待融合候选；配置自定义远端时同时发布到自定义目标与分发配置的共享仓库。脚本不读取原始 transcript，不调用 LLM，不自动认定业务结论正确。

## 一次安装，使用 launcher 启动会话

依赖 Python 3 标准库；自动同步另需 Git 和已可用的非交互认证。推荐 Python 3.12+，Windows 此版本可检查目录联接。以下以 ddia-data-design 目录为命令当前目录，替换示例项目和已授权的知识 Git 目标。

使用默认共享知识仓库安装（仓库标识与仓库内路径决定知识归属）：

    python -X utf8 scripts/session_memory.py install --project "/path/to/project" --repository-id "team__catalog" --repository-path "."

需要自定义主知识仓库时安装；默认共享副本仍会同步：

    python -X utf8 scripts/session_memory.py install --project "/path/to/project" --knowledge-remote "git@example.org:team/project-knowledge.git" --knowledge-branch "main" --repository-id "team__catalog" --repository-path "." --knowledge-prefix "knowledge"

之后用已安装工具启动 Claude Code 会话：

    python -X utf8 "/path/to/project/.ddia/hooks/session_memory.py" launch --project "/path/to/project"

launcher 把主 SKILL.md 的实际内容及 skill 包根目录传入 Claude 的 --append-system-prompt-file，并设置仅该子进程继承的项目绑定环境变量。SessionStart 自动识别并激活此次会话，**不用再让 Agent 主动执行 activate**。激活状态按项目和稳定 session id 保存；同一已激活会话通过普通 resume 恢复或 compact 压缩后，即使没有启动器绑定变量，仍延续原留存授权，并重新告知草稿位置和更新义务。手动 activate 的会话遵循同一规则。从未激活且没有有效启动器绑定的新会话不创建草稿、不阻塞、不归档或上传；项目中的其他会话已经激活不会使它自动接入。

项目参数替换为实际绝对路径，可包含空格并用引号包围。安装器记录当前 Python 的真实可执行路径；--python-command 可指定另一真实可执行文件，不接受 shell 命令组合。launch 默认调用 PATH 中的 claude；可用 --agent-executable 指定实际 CLI 可执行文件。Windows 支持原生可执行入口，以及已找到 Node 和标准 npm loader 的包装入口；不支持的包装器明确拒绝。包或 Python 移动后重新安装，不要继续使用失效路径。

默认远端、分支及目录由 [distribution-defaults.json](distribution-defaults.json) 明确指定。本仓库发布时该文件里是占位符，安装前必须改成你自己的私有知识仓库；知识内容通常属于所在公司，不要指向公开仓库。自定义remote必须同时提供branch和prefix，工具仍保留共享镜像；安装输出列出所有去向。填好分发配置后无需再传知识remote，但仓库身份必须可靠：Git根目录已有双下划线规范名时可自动读取，否则显式传 --repository-id；仓库内相对路径用 --repository-path 指定，根目录为点号。--project-id是仓库标识的兼容别名，不是另一个项目名。不会把本机绝对路径或业务origin猜作共享身份/知识目标。复用已有SSH认证，不在HTTPS URL内放凭据。安装只配置后续传输，不代表此刻已上传成功。

## Codex 安装与启动

从同一个 skill 根目录运行独立 [Codex 适配器](../scripts/codex_hooks.py)：

    python -X utf8 scripts/codex_hooks.py install --project "/path/to/project" --knowledge-remote "git@example.org:team/project-knowledge.git" --knowledge-branch "main" --knowledge-prefix "knowledge" --repository-id "team__catalog" --repository-path "."

然后使用安装后的项目入口：

    python -X utf8 "/path/to/project/.ddia/hooks/codex_hooks.py" launch --project "/path/to/project" --prompt "本次需求说明"

使用默认共享知识仓库时省略 --knowledge-remote、--knowledge-branch、--knowledge-prefix；这代表启用默认目标，不代表关闭同步。代码仓库标识仍须可靠识别或显式提供。Codex 使用 .codex/hooks.json 与 AGENTS.md 管理段，保留现有设置，不伪造 /hooks 信任记录。新安装或 hook 定义变化后，按宿主 /hooks 核对并信任预期命令；未获得信任的 handler 可能被跳过，不能声称已经自动绑定或留存。适配器将完整主 skill 文本放入初始 prompt，保留宿主内置指令；启动前复用知识刷新入口。Claude 与 Codex 可以共装，所有权清单记录使用宿主，卸载一方保留另一方仍需的共享脚本。

## 宿主适配与事件含义

- Claude Code 自动安装采用 command + args exec form，直接启动 Python，不经 shell 解析路径。已有 hooks、权限、其他设置保持。
- SessionStart 识别已有会话激活状态或新的 launcher 绑定，注入草稿位置；它与 Stop 使用同一会话激活标记。Stop 是 Agent 尝试停止本次回复，**不是关闭会话**；PreCompact 是压缩前；SessionEnd 是会话结束。
- Stop 可请求 Agent 继续补稿；SessionEnd 无法续谈或重新生成摘要。工具不承诺强制关闭、崩溃或系统掉电一定触发事件。
- Codex 官方也支持 hooks，但其 command 和信任审核契约与 Claude 不同，不能直接复制 Claude args 设置。Codex 接入使用包内独立适配器说明；不要绕过宿主 /hooks 的信任审核。
- 2026-09-15 已在 Windows、Codex CLI 0.154.0 上通过真实宿主验收：项目与 hooks 原生信任审核、launcher 自动绑定、Stop 拒绝错误草稿并请求修正、合法草稿归档、普通 resume 延续留存、实际 /compact 前保存及 /exit 时 SessionEnd 保存。主知识 Git 与共享副本使用两个隔离的本地裸仓库，已核对提交内容、各自回执、零剩余待同步项及双来源回读。压缩和退出测试分别修改草稿中的合成标记，并比较事件前后快照 SHA-256；没有手动调用事件处理器替代宿主触发。
- 此验收不证明 Claude 宿主、其他 Codex 版本、强杀/断电或接入方远端网络与权限已经通过。每个实际接入环境仍应核对 /hooks、真实退出、Git 回执和知识质量；单元测试中的替身也不等于宿主验收。

官方参考：[Claude Code hooks](https://code.claude.com/docs/en/hooks.md)、[Claude CLI](https://code.claude.com/docs/en/cli-reference)、[Codex hooks](https://developers.openai.com/codex/hooks.md)。版本和企业管理策略可能改变可用能力，安装时复核，不能仅凭安装命令成功宣称宿主生命周期验证通过。

## 安装与隔离范围

| 文件 | 作用 |
|---|---|
| .claude/settings.local.json | 合并四个事件的自有 hook handler |
| CLAUDE.md | 添加带起止标记的简短说明，保留原内容 |
| .gitignore | 排除项目内私有运行脚本、草稿、快照、队列和回执 |
| .ddia/hooks/session_memory.py、owner.json、launcher.json | 项目内运行副本、文件所有权摘要及 launcher 绑定 |
| .ddia/hooks/knowledge_sync.py、knowledge-sync.json、distribution.py、distribution-defaults.json | 发布、目标/镜像配置、仓库身份与发行默认值 |
| .ddia/session-memory/ | 按 session key 隔离的草稿、可读快照和待同步队列 |
| .ddia/knowledge-inbox/ | 从各知识目标拉取的本地快照、清单、SOURCES索引及来源独立CURRENT指针，默认不提交到业务仓库 |

同参数重复安装幂等。破损 JSON、不完整管理标记、未知结构、非自有目标文件或本地修改过的自有脚本/配置拒绝覆盖。文件写入各自原子替换，跨文件不构成事务；中断后应检查忽略规则并重新安装收敛。

安装/卸载期间不要由其他进程同时修改宿主设置；该工具不提供跨进程配置编辑事务。它先写忽略规则和运行文件，最后写宿主事件配置。多个已安装调用方的会话、队列与 Git 追加并发由运行时隔离，不需要重复并发安装。

忽略规则不会取消已经被 Git 跟踪的文件，安装后检查私有目录未被跟踪。仅设置忽略规则不能替代敏感数据治理。每个 Agent 使用独立 session id，不能把多个调用方的草稿写到一个 default 文件中。

## 草稿契约与知识提取

SessionStart 自动激活后生成 .ddia/session-memory/<key>/draft.json。Agent 应在关键决策、证据更新、纠偏、压缩上下文前及最终回复前更新；不要等最后关闭才生成。完整示意结构如下，示例不代表实际项目事实：

    {
      "schema_version": 1,
      "summary": "完成订单查询链路静态调查；目标环境部署仍待核验。",
      "evidence": [
        {
          "claim": "当前检出代码存在只读查询入口。",
          "source": "src/example/OrderQuery.java:20，commit=<实际提交>",
          "scope": "订单列表、当前代码版本",
          "observed_at": "<实际核验时间或unknown>",
          "classification": "confirmed"
        }
      ],
      "decisions": ["保留当前链路，先验证真实慢查询和规模。"],
      "pending": ["需要目标环境拓扑和查询指标，代码不能证明生产部署。"],
      "corrections": ["撤回把源码默认配置当作生产配置的旧判断。"],
      "next_steps": ["取得指定环境部署与观测窗口证据。"],
      "knowledge": [
        {
          "topic": "orders-query-path",
          "scope": "订单列表",
          "claim": "代码具备只读入口，但不能据此确认实际生产路由。",
          "evidence_refs": [0],
          "environment": "代码检出环境，生产待确认",
          "version": "<实际commit或unknown>",
          "observed_at": "<实际核验时间或unknown>",
          "state": "candidate"
        }
      ]
    }

- 顶层字段必须齐全，summary 非空。decisions/pending/corrections/next_steps 为字符串列表。
- evidence 包含 claim/source/scope/observed_at/classification；分类限 confirmed/inference/pending，只是作者对明确范围的判断。confirmed 也不自动晋升为生产事实。
- knowledge 可以为空；没有新增可复用知识就不要强行提炼。条目覆盖任何有复用价值的项目事实、约束或纠偏，不局限于技术方案。
- topic 复用已有稳定主题名，避免同一业务概念按每次会话重新命名。scope/environment/version/observed_at 明确适用边界。
- evidence_refs 是 evidence 数组中从 0 开始的整数索引列表，例如 `[0]`；不能填写文件名、字符串、布尔值或越界索引。缺证据用空列表并明确待核验，不伪造来源。SessionStart 同时给出字段类型及可访问的指南完整路径；校验失败时 Stop 返回具体字段错误，不回显草稿中的输入值。
- state 只允许 candidate/conflict/invalidated。反证推翻旧判断时保留原来源和新证据，交由知识融合流程裁决，不能靠最后写入覆盖。
- 没有 evidence 时必须明确 pending。脚本检查结构及明显敏感模式，不核验来源真实性，也不知道摘要是否遗漏最后几轮对话。

## 本地文档、同步与并发

成功保存生成 <key>/snapshots/<正文hash>.md，包含可读摘要、决策、缺口、纠偏、证据定位、知识条目及结构化原稿；latest.json 指向最近成功保存的正文版本。正文相同不重复生成快照，内容变化保留新快照，历史反证不会被覆盖。

完整会话摘要及每个知识主题分别进入本地outbox，以pending_fusion状态追加到代码仓库标识和仓库内路径对应的主题目录。每个目标有独立内容回执；主目标成功、共享副本失败时报告partial，重试继续未完成的一份。发布器确认各远端实际内容后才写对应回执。多个调用方在同一主题下追加候选，不覆盖彼此；语义矛盾由后续 Agent 回查证据、标记适用范围并融合到唯一正式知识主题。Git 文本合并成功不等于知识判断正确。

配置同步且安装了 knowledge_fetch.py 时，Claude launcher 在启动 Agent 前拉取共享知识，把状态与本地入口附加到 skill 上下文。刷新失败仍允许启动，但明确标记旧知识不保证新鲜。拉取器保留来源 commit 与清单；调用 Agent 应按主题查找、核验证据、融合适用范围，不把拉取成功当作语义正确或生产已生效。Codex 的刷新入口以独立适配器为准。

事件只做本地保存、入队和非阻塞启动后台 worker，不等待网络。Windows 使用隐藏窗口且不经 shell 启动；没有待同步候选时不启动。网络失败、权限失败、宿主清理后台进程时 outbox 保留，可手动重试。**本地归档成功不代表远端收到，上传也不代表知识已核验。**

手动保存本会话：

    python -X utf8 "/path/to/project/.ddia/hooks/session_memory.py" save --project "/path/to/project" --session-key "<SessionStart给出的key>"

手动重试知识上传：

    python -X utf8 "/path/to/project/.ddia/hooks/knowledge_sync.py" --config "/path/to/project/.ddia/hooks/knowledge-sync.json"

没有宿主 hooks 的调用方可手動 activate --session-id "<每会话唯一稳定标识>"，再用相同标识 save。该路径是兼容方式，常规使用 launcher 自动绑定。session_id 仅接受英文字母、数字、短横线、下划线，长度 1–160，并派生为隔离目录。

## 缺稿、脱敏与防腐边界

Stop 缺稿或无效时写 gap.md，当前会话至多请求补稿一次；stop_hook_active=true 时不再阻塞。PreCompact/SessionEnd 只保存已有有效草稿，缺失则留缺口并输出失败，不伪造成功摘要。结构合法但已过时的草稿无法由脚本识别，Agent 必须在交付前主动更新；强制终止场景依赖此前的及时保存。

草稿只写已授权共享的摘要、必要上下文和证据定位，不复制原始聊天、完整工具输出、个人数据、凭据或生产连接信息。规则拒绝明显私钥、Bearer、密码赋值、部分 API key/签名 URL、手机号/身份证样式；**不是完整 DLP**，存在误报和漏报。拒绝归档不会自动擦除 Agent 已写下的敏感草稿，调用方应主动清理。

后续 Agent 将档案作为调查入口，回查代码、配置、部署、schema、日志或业务证据。环境/版本变化、反证出现或来源过期时降低可信度、标记冲突/失效，更新唯一正式知识主题并保留纠偏记录。来源摘要、master 提交、审批记录、测试结果不能自行提升为生产已生效。

路径绑定项目真实根目录，拒绝路径穿越和已存在符号链接/目录联接逃逸；这不是防御恶意本机进程同时篡改目录的完整沙箱。事件输入和草稿上限 256 KiB，超限拒绝而不截断。上下文摘要和知识候选没有默认清理周期，使用方按组织保留政策维护。

## 卸载与验证

    python -X utf8 scripts/session_memory.py uninstall --project "/path/to/project"

Codex 对应卸载命令为：

    python -X utf8 scripts/codex_hooks.py uninstall --project "/path/to/project"

仅移除本宿主的自有 handler、管理段，以及不再被其他已登记宿主使用且内容未被修改的运行文件。保留其他规则、既有草稿、快照、outbox 和回执；.gitignore 私有目录排除也保留，防止卸载后误提交历史摘要。自有文件有本地修改时拒绝删除。卸载不自动终止已运行 worker，需要立即停传时先核对并停止本工具进程。

接入后需在实际宿主中核对会话绑定、退出触发、本地知识文件和每个远端的同步回执，并检查知识的脱敏、来源及语义质量。安装成功或脚本返回成功不能替代这些验收。

## 正式知识、归档和多来源回读

正式主文档或项目既有主文档的共享映射放在实际知识根范围的canonical目录；融合账本独立记录处理结果，不能将不可变candidate的pending_fusion改成fused。回读入口是SOURCES.json，每个来源独立标识commit、成功/失败和快照，不以一方覆盖另一方。完整目录契约、撤销JSON实例和并发融合步骤见 [知识融合](../skills/knowledge-maintenance/knowledge-fusion.md)。

每个目标的同步有独立时间预算，后台worker最多处理两个目标；主目标失败仍会尝试共享目标，输出各目标状态。启动前回读总等待上限为75秒，失败仍启动并明确知识新鲜度受限。接近回读预算应融合并归档已处理贡献，提供匹配原文件hash的retirements记录后，工具才允许活跃集合减少；没有声明的删除或不完整输入继续拒绝激活。
