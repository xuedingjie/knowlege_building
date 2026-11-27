# 验收与验证资产

下面的样例用同一套账户余额规则，金额都用整数分。可用余额是账户余额减去冻结金额。冻结和解冻只改冻结金额，扣减用可用余额，退款补偿把已经扣掉的钱退回账户。

- BDD 用 Gherkin 写出完整流程，也检查超额操作会被拒绝、同一退款流水来两次也只入账一次。执行步骤用内存账户和 pytest-bdd。[场景](bdd/example/balance_compensation.feature) · [执行步骤](bdd/example/test_balance_compensation_bdd.py)
- Hypothesis 把入账、冻结、扣减、解冻和退款随机交错执行，检查余额不会变负，账户余额加累计扣款等于累计入账加累计退款。样例也重现了用旧快照扣款出错的情况。[状态机](stateful/example/test_balance_state_machine.py)
- Quint 模拟多个服务同时扣款，包括共享锁过期和不加锁读取。两组用同一套动作，有守卫的那组在提交时原子检查当时的可用余额。[并发模型](formal/example/balance_concurrency.qnt)

重点流程可以用 Gherkin 记成能重复跑的场景。用 Playwright 验页面时，记录 `console.error` 和 `pageerror`，等按钮状态、页面文字或请求这类看得见的结果。多步状态变化或资金守恒适合用状态机测。高风险并发写入还可以用 Quint 查必须始终成立的条件。

## 工程变更门禁配置

- 把 `tools/engineering-change/repos.example.json` 复制成同目录的 `repos.json`，填仓库别名、语言和路径。`code_root` 是相对于工作区的路径，仓库路径再相对于 `code_root`。用 `--config` 可以换清单，`--code-root` 可以换代码根目录。
- 在 `tools/engineering-change/gate-config.json` 的 `string_lock_keys` 里写字符串锁键，格式看 `gate-config.example.json`。这个文件可不配。重复传 `--string-lock-key` 可以追加锁键。
- 知识库检查默认读工作区的 `docs/`。要检查其他知识库，用 `check_kb_sync.py --docs` 指定根目录。

## 运行样例

在仓库根目录跑 BDD 和 Hypothesis 样例。

```powershell
python -X utf8 -m pytest 'kb-skeleton/docs/70-验收与验证资产' -q
```

Quint 有守卫的那组随机查最多 2,000 条轨迹，每条最多跑 20 步。无守卫的那组用固定随机种子跑出可用余额为负的例子，预期退出码是 1。Windows PowerShell 用 `quint.cmd`，其他环境用 `quint`。

```powershell
$model = 'kb-skeleton/docs/70-验收与验证资产/formal/example/balance_concurrency.qnt'
quint.cmd run --backend=typescript --seed=0xC0FFEE --max-samples=2000 --max-steps=20 --step=step_guarded --invariant=inv_safety $model
quint.cmd run --backend=typescript --seed=0xC0FFEE --max-samples=500 --max-steps=20 --step=step_unguarded --invariant=inv_safety $model
```

把知识库骨架复制到工作区后，命令里的 `kb-skeleton/docs/` 改成 `docs/`。

## 只读 SQL 巡检

`tools/assurance-invariants/catalog/example/ACCOUNT_BALANCE_NON_NEGATIVE.sql` 用 `app_test` 数据源，查 `account_balance` 里余额、冻结金额或可用余额小于零的记录。查出零行才算通过。

把 `tools/assurance-invariants/datasources.example.json` 复制成同目录的 `datasources.json`，按本地数据源填 `type` 和 `env_prefix`。连接信息放在工作区根目录的 `.env`。比如前缀为 `APP_TEST_DB` 时，MySQL 用 `APP_TEST_DB_URL`、`APP_TEST_DB_USERNAME` 和 `APP_TEST_DB_PASSWORD`。`type` 是 `pg` 时，按配置前缀填 `_HOST`、`_DATABASE`、`_USER`、`_PASSWORD` 和可选的 `_PORT`。

```powershell
python -X utf8 tools/assurance-invariants/run.py --domain example --id ACCOUNT_BALANCE_NON_NEGATIVE
```
