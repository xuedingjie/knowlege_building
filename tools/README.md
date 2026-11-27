# 门禁脚本

全部只读，不改业务仓库、不连生产写库。复制到工作区根目录后使用，约定脚本位于 `<工作区>/tools/<子目录>/`，工作区根下有 `docs/`、`code_repository/` 和 `.env`。只依赖 Python 3 标准库和 Git；只读 SQL 巡检需要对应数据库驱动。

## engineering-change/

| 脚本 | 什么时候用 | 做什么 |
|---|---|---|
| `enumerate_shared_writers.py` | 设计阶段，改动涉及共享表、跨语言锁键或核心枚举 | 只读扫描各仓默认分支（`origin/master`，没有就回退 `origin/main`），列出读写入口、锁方式，提示跨语言锁类型冲突；跳过的仓库显式报告 |
| `diff_gate.py` | 代码改完、进入盲审前 | 按 `base...head` 三点法只看本分支改动，检查改动范围（白/黑名单）和静态红线 |
| `check_kb_sync.py` | 知识沉淀后、合入前 | 检查事实正文零孤儿、零重复主归属、零断链、零反向引用变更串联单 |
| `test_scripts.py` | 改了上面三个脚本之后 | 在临时目录造 Git 仓和知识库骨架跑回归，不碰真实仓库 |

### 配置

```bash
cp tools/engineering-change/repos.example.json tools/engineering-change/repos.json
cp tools/engineering-change/gate-config.example.json tools/engineering-change/gate-config.json   # 可选
```

- `repos.json`：`code_root`（相对工作区根）和仓库清单，每项 `alias`、`language`、`path`（相对 `code_root`）。缺失时脚本报错退出，不会静默扫空集。
- `gate-config.json`：`string_lock_keys`，列出各语言用 Redis 字符串 `SET NX` 实现、其他语言也会加锁的锁键前缀。`diff_gate.py` 发现同一键被 Redisson `getLock`（Hash 结构）使用时会报 `BLOCKING`。也可以用 `--string-lock-key` 临时补充。

这两个文件含项目信息，建议加入工作区 `.gitignore`，不要提交到公开仓库。

### 用法

```bash
# 设计前：谁在写这张表、用什么锁
python tools/engineering-change/enumerate_shared_writers.py --resource account_balance
python tools/engineering-change/enumerate_shared_writers.py --resource balanceMutationLock --json

# 改完后：范围与红线
python tools/engineering-change/diff_gate.py --repo code_repository/java/order-service \
  --base origin/master --head HEAD --whitelist "src/main/java/**/balance/**" --blacklist "**/pom.xml"

# 沉淀后：知识库回挂
python tools/engineering-change/check_kb_sync.py

# 回归
python -m unittest discover -s tools/engineering-change -v
```

`diff_gate.py` 的 `BLOCKING` 项（命中黑名单、仓内临时 `.sql`、`INSERT IGNORE`、无效 `ON DUPLICATE KEY UPDATE`、`forceUnlock`、跨语言字符串锁键误用 `getLock`、E2E `waitForTimeout` 固定 sleep）必须修净；`WARN` 项（超白名单、新增 `FOR UPDATE`、无法静态解析的锁键、疑似未脱敏日志、`unlock` 缺所有权检查、仓内私加过程文档）逐条给理由或清理。

它是基于正则的轻量检查，不是编译器。复杂多态、反射、非标准写法的漏报和误报交给关口 3 盲审处理，不要为语法边角无限加固。

## assurance-invariants/

运行态只读 SQL 不变量巡检：每个 `.sql` 查出“违反不变量的行”，0 行即通过。

```bash
cp tools/assurance-invariants/datasources.example.json tools/assurance-invariants/datasources.json
# 在工作区 .env 里按 env_prefix 填连接信息（只读账号）
python tools/assurance-invariants/run.py --domain example --id ACCOUNT_BALANCE_NON_NEGATIVE
```

SQL 文件头部用注释声明 `id`、`name`、`datasource`、`severity`、`owner`、`description`，格式见 `catalog/example/ACCOUNT_BALANCE_NON_NEGATIVE.sql`。脚本在只读会话里执行并设置语句超时。连生产需要单独授权。
