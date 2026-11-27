"""用临时 Git 仓和知识库验证工程变更门禁。"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ENUM_SCRIPT = SCRIPT_DIR / "enumerate_shared_writers.py"
DIFF_SCRIPT = SCRIPT_DIR / "diff_gate.py"
KB_SYNC_SCRIPT = SCRIPT_DIR / "check_kb_sync.py"


def git(cwd: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "core.hooksPath=.git/hooks", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )


def init_git_repo(repo: pathlib.Path) -> None:
    repo.mkdir(parents=True)
    git(repo, "init", "--template=")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "commit.gpgsign", "false")


def copy_workspace_script(script: pathlib.Path, workspace: pathlib.Path) -> pathlib.Path:
    """把测试入口放入临时工作区，以验证脚本按自身位置定位配置。"""
    target = workspace / "tools" / script.parent.name / script.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(script, target)
    return target


class TestDiffGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = pathlib.Path(tmp.name)
        self.repo = workspace / "repo"
        init_git_repo(self.repo)
        gate_script = copy_workspace_script(DIFF_SCRIPT, workspace)
        self.gate_config = gate_script.with_name("gate-config.json")
        self.gate_cmd = [sys.executable, str(gate_script), "--repo", str(self.repo)]
        self.balance_gate_cmd = [*self.gate_cmd, "--string-lock-key", "balanceMutationLock"]
        (self.repo / "src" / "main" / "java").mkdir(parents=True)
        (self.repo / "src" / "main" / "java" / "App.java").write_text(
            "class App {\n"
            "  static final String BALANCE_LOCK = \"balanceMutationLock_\";\n"
            "  void existing() {\n"
            "    if (lock.isHeldByCurrentThread()) {\n"
            "      lock.unlock();\n"
            "    }\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "OtherJob.java").write_text(
            "class OtherJob {\n"
            "  static final String KEY = \"other_safe_job_\";\n"
            "  void job(String id) {\n"
            "    String lockKey = \"unrelated_safe_job:\" + id;\n"
            "    redissonClient.getLock(OtherJob.KEY + id);\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 准备跨行参数样例，让后续变更只引用已存在的 BAD_CONST。
        (self.repo / "src" / "main" / "java" / "ExistingMultiline.java").write_text(
            "class ExistingMultiline {\n"
            "  static final String SAFE_CONST = \"safe_old_prefix_\";\n"
            "  static final String BAD_CONST = \"balanceMutationLock_\";\n"
            "  void m1(String orderId) {\n"
            "    redissonClient.getLock(\n"
            "      SAFE_CONST + orderId\n"
            "    );\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 准备仅改锁键常量的样例，其中只有 m2 使用 MY_KEY。
        (self.repo / "src" / "main" / "java" / "ExistingConstOnly.java").write_text(
            "class ExistingConstOnly {\n"
            "  static final String MY_KEY = \"safe_old_prefix_\";\n"
            "  void m1(String orderId) {\n"
            "    redissonClient.getLock(\"safe_unrelated_lock_\" + orderId);\n"
            "  }\n"
            "  void pad1() {}\n  void pad2() {}\n  void pad3() {}\n  void pad4() {}\n  void pad5() {}\n"
            "  void m2(String orderId) {\n"
            "    redissonClient.getLock(MY_KEY + orderId);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "base")

    def test_clean_change_and_three_dot_merge_base_isolation(self):
        base_branch = subprocess.check_output(
            ["git", "-C", str(self.repo), "rev-parse", "--abbrev-ref", "HEAD"], text=True
        ).strip()
        git(self.repo, "checkout", "-b", "feat/clean")
        (self.repo / "src" / "main" / "java" / "Clean.java").write_text(
            "class Clean {\n"
            "  static final String SAFE = \"bill_audit_lock_\";\n"
            "  void ok(String orderId) {\n"
            "    String lockKey = SAFE + orderId;\n"
            "    logger.info(\"获取锁 lockKey={}\", lockKey);\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 覆盖跨行方法声明和日志文本，两个方法各自使用名为 lockKey 的局部变量。
        (self.repo / "src" / "main" / "java" / "MixedLegal.java").write_text(
            "class MixedLegal {\n"
            "  void changeBalance(String orderId) {\n"
            "    // balanceMutationLock 使用字符串锁，禁止调用 redissonClient.getLock(lockKey)\n"
            "    logger.warn(\"此处使用字符串锁，禁止调用 redissonClient.getLock(balanceMutationLock)\");\n"
            "    String lockKey = \"balanceMutationLock_\" + orderId;\n"
            "    stringRedisTemplate.opsForValue().setIfAbsent(lockKey, \"1\");\n"
            "  }\n"
            "  public void billAudit(\n"
            "      String billId,\n"
            "      String tenantId) {\n"
            "    String lockKey = \"bill_audit_lock:\" + billId;\n"
            "    if (billId != null) {\n"
            "      redissonClient.getLock(lockKey);\n"
            "    }\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 验证带或不带反引号的有效算术更新均能通过。
        (self.repo / "src" / "main" / "resources").mkdir(parents=True)
        (self.repo / "src" / "main" / "resources" / "ValidMapper.xml").write_text(
            "<insert>\n"
            "INSERT INTO stats VALUES (#{id}, #{amt})\n"
            "ON DUPLICATE KEY UPDATE\n"
            "  amount = amount + VALUES(amount),\n"
            "  `cnt` = `cnt` + 1,\n"
            "  `balance` = `balance` - #{amount},\n"
            "  `total` = `total` + VALUES(`total`),\n"
            "  version = version + 1,\n"
            "  x_id = id\n"
            "</insert>\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "feat clean")

        git(self.repo, "checkout", base_branch)
        (self.repo / "src" / "main" / "java" / "MasterOnly.java").write_text(
            'class MasterOnly { String q = "INSERT IGNORE INTO foo VALUES (1)"; }\n', encoding="utf-8"
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "master moves forward")

        proc = subprocess.run(
            [
                *self.balance_gate_cmd,
                "--base", base_branch, "--head", "feat/clean",
                "--whitelist", "src/main/java/Clean.java,src/main/java/MixedLegal.java,src/main/resources/ValidMapper.xml",
                "--strict-whitelist", "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["pass"], data["findings"])
        self.assertEqual(data["findings"], [])

    def test_catches_cross_hunk_wrongtype_multiline_upsert_deleted_guard_chinese_path_steps_sleep_and_multilang_pii(self):
        (self.repo / "src" / "main" / "java" / "App.java").write_text(
            "class App {\n"
            "  static final String BALANCE_LOCK = \"balanceMutationLock_\";\n"
            "  void existing() {\n"
            "    lock.unlock();\n"
            "  }\n"
            "  void pad1() {}\n  void pad2() {}\n  void pad3() {}\n  void pad4() {}\n  void pad5() {}\n"
            "  void bad(String orderId) {\n"
            "    String lockKey = BALANCE_LOCK + orderId;\n"
            "    redissonClient.getLock(lockKey);\n"
            "    lock.forceUnlock();\n"
            "    logger.info(\"userMobile={}\", userMobile);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "resources").mkdir(parents=True)
        (self.repo / "src" / "main" / "resources" / "Mapper.xml").write_text(
            "<insert>\nINSERT INTO t VALUES (1)\nON DUPLICATE KEY UPDATE\n  `id` = `id`\n</insert>\n"
            "<insert>INSERT IGNORE INTO t VALUES (2)</insert>\n",
            encoding="utf-8",
        )
        (self.repo / "sub-mod").mkdir()
        (self.repo / "sub-mod" / "临时修复.sql").write_text("SELECT 1;\n", encoding="utf-8")
        (self.repo / "steps").mkdir()
        (self.repo / "steps" / "payment.ts").write_text("await page.waitForTimeout(3000);\n", encoding="utf-8")
        (self.repo / "app.php").write_text("<?php\nLog::info('mobile=' . $mobile);\n", encoding="utf-8")
        (self.repo / "svc.go").write_text("package svc\nfunc f(phone string) { log.Infof(\"phone=%s\", phone) }\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "bad")

        proc = subprocess.run(
            [
                *self.balance_gate_cmd,
                "--base", "HEAD~1", "--head", "HEAD", "--blacklist", "sub-mod/*", "--json",
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        blocking_rules = {f["rule"] for f in data["findings"] if f["severity"] == "BLOCKING"}
        warn_rules = {f["rule"] for f in data["findings"] if f["severity"] == "WARN"}
        self.assertIn("CROSS_LANG_LOCK_WRONGTYPE", blocking_rules)
        self.assertIn("REDIS_FORCE_UNLOCK", blocking_rules)
        self.assertIn("INSERT_IGNORE_SWALLOW", blocking_rules)
        self.assertIn("NOOP_DUPLICATE_KEY_UPDATE", blocking_rules)
        self.assertIn("TEMP_SQL_IN_REPO", blocking_rules)
        self.assertIn("BLACKLIST_HIT", blocking_rules)
        self.assertIn("PLAYWRIGHT_FIXED_SLEEP", blocking_rules)
        self.assertIn("UNLOCK_NO_OWNERSHIP_CHECK", warn_rules)
        pii_paths = {f["path"] for f in data["findings"] if f["rule"] == "POTENTIAL_PII_LOG"}
        self.assertEqual(pii_paths, {"src/main/java/App.java", "app.php", "svc.go"})

    def test_lock_advanced_bypasses_all_caught_at_exact_call_lines(self):
        (self.repo / "src" / "main" / "java" / "LockKeys.java").write_text(
            "package com.foo;\n"
            "public class LockKeys {\n"
            "  public static final String BASE = \"balanceMutationLock_\";\n"
            "  public static final String WRAPPED = \"biz:\" + BASE;\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "LockCases.java").write_text(
            "import static com.foo.LockKeys.WRAPPED;\n"                                          # L1
            "class LockCases {\n"                                                                # L2
            "  static final String BAD_TPL = \"balanceMutationLock:{id}\";\n"          # L3
            "  static final String BAD_PRE = \"balanceMutationLock\";\n"               # L4
            "  static final String MULTILINE_BAD = \"biz:\"\n"                                   # L5
            "      + \"balanceMutationLock_\";\n"                                      # L6
            "  void cases(String orderId, String dynamicKey) {\n"                                # L7
            "    redissonClient.getLock(\n"                                                      # L8
            "      \"balanceMutationLock_\" + orderId\n"                               # L9
            "    );\n"                                                                           # L10
            "    redissonClient.getLock(getPrefix() + \"balanceMutationLock_\" + orderId);\n"  # L11
            "    redissonClient.getLock(BAD_TPL.replace(\"{id}\", orderId));\n"                  # L12
            "    redissonClient.getLock(BAD_PRE.concat(\":account:\" + orderId));\n"                 # L13
            "    redissonClient.getLock(MULTILINE_BAD + orderId);\n"                             # L14
            "    redissonClient.getLock(LockKeys.WRAPPED + orderId);\n"                          # L15
            "    redissonClient.getLock(WRAPPED + orderId);\n"                                   # L16
            "    redissonClient.getLock(ExternalJar.UNKNOWN_KEY + \":\" + orderId);\n"           # L17
            "    String lockKey = dynamicKey + \":\" + orderId;\n"                               # L18
            "    redissonClient.getLock(lockKey);\n"                                             # L19
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "lock edge cases")

        proc = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2)
        data = json.loads(proc.stdout)
        wt_lines = {f["line"] for f in data["findings"] if f["rule"] == "CROSS_LANG_LOCK_WRONGTYPE" and f["path"].endswith("LockCases.java")}
        unv_lines = {f["line"] for f in data["findings"] if f["rule"] == "LOCK_KEY_UNVERIFIED" and f["path"].endswith("LockCases.java")}
        # 逐一断言七处调用行的阻断结果，确保反向追踪无法掩盖漏检。
        self.assertTrue({8, 11, 12, 13, 14, 15, 16}.issubset(wt_lines), f"Missing call lines: got {wt_lines}")
        self.assertEqual(unv_lines, {17, 19}, f"Unexpected unverified lines: {unv_lines}")

    def test_editing_only_multiline_arg_without_literal_and_constant_source_independently(self):
        # 仅修改已有多行调用的参数行，验证即使差异中没有锁键字面量也能识别。
        (self.repo / "src" / "main" / "java" / "ExistingMultiline.java").write_text(
            "class ExistingMultiline {\n"
            "  static final String SAFE_CONST = \"safe_old_prefix_\";\n"
            "  static final String BAD_CONST = \"balanceMutationLock_\";\n"
            "  void m1(String orderId) {\n"
            "    redissonClient.getLock(\n"
            "      BAD_CONST + orderId\n"
            "    );\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 仅修改常量值，验证反向追踪只关联实际使用 MY_KEY 的 m2。
        (self.repo / "src" / "main" / "java" / "ExistingConstOnly.java").write_text(
            "class ExistingConstOnly {\n"
            "  static final String MY_KEY = \"balanceMutationLock_\";\n"
            "  void m1(String orderId) {\n"
            "    redissonClient.getLock(\"safe_unrelated_lock_\" + orderId);\n"
            "  }\n"
            "  void pad1() {}\n  void pad2() {}\n  void pad3() {}\n  void pad4() {}\n  void pad5() {}\n"
            "  void m2(String orderId) {\n"
            "    redissonClient.getLock(MY_KEY + orderId);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "independent multiline arg and const edit")

        proc = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout)
        data = json.loads(proc.stdout)
        hits = {(f["path"], f["line"], f["rule"]) for f in data["findings"]}
        self.assertIn(("src/main/java/ExistingMultiline.java", 6, "CROSS_LANG_LOCK_WRONGTYPE"), hits)
        self.assertIn(("src/main/java/ExistingConstOnly.java", 2, "CROSS_LANG_LOCK_WRONGTYPE"), hits)

    def test_reverse_trigger_no_false_blocking_on_common_name_and_catches_multiline_or_builder_or_javadoc(self):
        # 常见 KEY 同名与本地 lockKey 包装方法应触发预警，历史调用归属其他类。
        (self.repo / "src" / "main" / "java" / "BalanceWrapper.java").write_text(
            "class BalanceWrapper {\n"
            "  public static final String KEY = \"balanceMutationLock_\";\n"
            "  void lock(String orderId) {\n"
            "    String lockKey = \"balanceMutationLock_\" + orderId;\n"
            "    redisStringLockWrapper.tryLock(lockKey, 10);\n"
            "  }\n"
            "  String buildKey(String orderId) {\n"
            "    return \"balanceMutationLock_\" + orderId;\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "legal wrapper and common const name")

        proc_a = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc_a.returncode, 0, proc_a.stdout)
        data_a = json.loads(proc_a.stdout)
        self.assertEqual(data_a["blocking_count"], 0, data_a["findings"])
        warn_lines = {f["line"] for f in data_a["findings"] if f["rule"] == "LOCK_KEY_SOURCE_CHANGED"}
        # 第 2、4、8 行分别覆盖同名常量、包装变量和直接返回锁键，应均发出预警。
        self.assertEqual(warn_lines, {2, 4, 8}, data_a["findings"])

        # 修改跨行常量后，调用方仍应被阻断。Javadoc 里出现的 setIfAbsent() 不代表真实调用。
        (self.repo / "src" / "main" / "java" / "MultiConst.java").write_text(
            "/** 此锁键用于 setIfAbsent() */\n"
            "public class MultiConst {\n"
            "  public static final String BALANCE_KEY =\n"
            "      \"safe_initial_\";\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "MultiCaller.java").write_text(
            "class MultiCaller {\n"
            "  void run(String orderId) { redissonClient.getLock(MultiConst.BALANCE_KEY + orderId); }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "add safe MultiConst")

        (self.repo / "src" / "main" / "java" / "MultiConst.java").write_text(
            "/** 此锁键用于 setIfAbsent() */\n"
            "public class MultiConst {\n"
            "  public static final String BALANCE_KEY =\n"
            "      \"balanceMutationLock_\";\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "change multiline MultiConst to dangerous key")

        proc_b = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc_b.returncode, 2, proc_b.stdout)
        data_b = json.loads(proc_b.stdout)
        rules_b = {(f["path"], f["rule"]) for f in data_b["findings"] if f["severity"] == "BLOCKING"}
        self.assertIn(("src/main/java/MultiConst.java", "CROSS_LANG_LOCK_WRONGTYPE"), rules_b)

    def test_staged_mode_reads_index_not_worktree_for_caller(self):
        (self.repo / "src" / "main" / "java" / "LockConst.java").write_text(
            "class LockConst { static final String STAGED_KEY = \"balanceMutationLock_\"; }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "Caller.java").write_text(
            "class Caller { void run(String orderId) { redissonClient.getLock(LockConst.STAGED_KEY + orderId); } }\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        # 仅在工作树中把 LockConst 改为安全锁键，保留暂存区里的冲突锁键。
        (self.repo / "src" / "main" / "java" / "LockConst.java").write_text(
            "class LockConst { static final String STAGED_KEY = \"safe_other_key_\"; }\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD", "--head", "STAGED", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout)
        data = json.loads(proc.stdout)
        # 断言 Caller.java 的调用本身触发跨语言锁类型冲突。
        caller_rules = {f["rule"] for f in data["findings"] if f["path"] == "src/main/java/Caller.java" and f["severity"] == "BLOCKING"}
        self.assertIn("CROSS_LANG_LOCK_WRONGTYPE", caller_rules, data["findings"])

    def test_worktree_catches_untracked_temp_sql_and_untracked_cross_file_wrongtype(self):
        (self.repo / "untracked_fix.sql").write_text("UPDATE foo SET a=1;\n", encoding="utf-8")
        (self.repo / "src" / "main" / "java" / "UntrackedConst.java").write_text(
            "public class UntrackedConst { public static final String UT_KEY = \"balanceMutationLock_\"; }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "UntrackedCaller.java").write_text(
            "class UntrackedCaller { void run(String orderId) { redissonClient.getLock(UntrackedConst.UT_KEY + orderId); } }\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD", "--head", "WORKTREE", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout)
        data = json.loads(proc.stdout)
        blocking = {(f["path"], f["rule"]) for f in data["findings"] if f["severity"] == "BLOCKING"}
        self.assertIn(("untracked_fix.sql", "TEMP_SQL_IN_REPO"), blocking)
        self.assertIn(("src/main/java/UntrackedCaller.java", "CROSS_LANG_LOCK_WRONGTYPE"), blocking)

    def test_multiline_sig_long_method_param_isolation_and_const_with_setifabsent_or_doc_string(self):
        # 跨行方法声明及超过 60 行的方法体中，冲突局部变量仍应被阻断。
        pad_lines = "".join(f"    int p{i} = {i};\n" for i in range(65))
        (self.repo / "src" / "main" / "java" / "LongAndMultiSig.java").write_text(
            "class LongAndMultiSig {\n"
            "  void safeFirst(String billId) {\n"
            "    String lockKey = \"bill_audit_lock:\" + billId;\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "  public void badMultiSig(\n"
            "      Long orderId,\n"
            "      String payNo) {\n"
            "    String lockKey = \"balanceMutationLock_\" + orderId;\n"
            + pad_lines
            + "    if (orderId != null) {\n"
            "      redissonClient.getLock(lockKey);\n"
            "    }\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        # 动态形参无法追溯时应预警，即使同一类中存在合法字符串锁。
        (self.repo / "src" / "main" / "java" / "ParamHelper.java").write_text(
            "class ParamHelper {\n"
            "  void safeLocal(String id) {\n"
            "    String lockKey = \"safe_audit_lock:\" + id;\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "  void legalBalance(String orderId) {\n"
            "    String lockName = \"balanceMutationLock_\" + orderId;\n"
            "    stringRedisTemplate.opsForValue().setIfAbsent(lockName, \"1\");\n"
            "  }\n"
            "  void doWithLock(String lockName, Runnable r) {\n"
            "    redissonClient.getLock(lockName);\n"
            "  }\n"
            "  void dynamicWrapper(String lockKey) {\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "multiline sig, long method, and param isolation")

        proc1 = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc1.returncode, 2, proc1.stdout)
        d1 = json.loads(proc1.stdout)
        long_blocking = [f for f in d1["findings"] if f["path"].endswith("LongAndMultiSig.java") and f["severity"] == "BLOCKING"]
        param_blocking = [f for f in d1["findings"] if f["path"].endswith("ParamHelper.java") and f["severity"] == "BLOCKING"]
        param_warns = [f for f in d1["findings"] if f["path"].endswith("ParamHelper.java") and f["rule"] == "LOCK_KEY_UNVERIFIED"]
        self.assertTrue(any(f["rule"] == "CROSS_LANG_LOCK_WRONGTYPE" for f in long_blocking), d1["findings"])
        self.assertEqual(param_blocking, [], f"ParamHelper must NOT false-BLOCK: {param_blocking}")
        self.assertEqual(len(param_warns), 2, d1["findings"])

        # 类里同时存在真实字符串锁和含同名方法的字符串时，仍须定位跨文件的冲突调用。
        (self.repo / "src" / "main" / "java" / "ServiceWithConst.java").write_text(
            "public class ServiceWithConst {\n"
            "  public static final String DOC = \"Use setIfAbsent() only\";\n"
            "  public static final String SVC_BALANCE_KEY = \"safe_v1_\";\n"
            "  void localLock(String id) { stringRedisTemplate.opsForValue().setIfAbsent(SVC_BALANCE_KEY + id, \"1\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "ExtBadCaller.java").write_text(
            "class ExtBadCaller { void go(String id) { redissonClient.getLock(ServiceWithConst.SVC_BALANCE_KEY + id); } }\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "add ServiceWithConst and ExtBadCaller")

        (self.repo / "src" / "main" / "java" / "ServiceWithConst.java").write_text(
            "public class ServiceWithConst {\n"
            "  public static final String DOC = \"Use setIfAbsent() only\";\n"
            "  public static final String SVC_BALANCE_KEY = \"balanceMutationLock_\";\n"
            "  void localLock(String id) { stringRedisTemplate.opsForValue().setIfAbsent(SVC_BALANCE_KEY + id, \"1\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "change SVC_BALANCE_KEY in file with setIfAbsent")

        proc2 = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc2.returncode, 2, proc2.stdout)
        d2 = json.loads(proc2.stdout)
        svc_blocking = [f for f in d2["findings"] if f["path"].endswith("ServiceWithConst.java") and f["rule"] == "CROSS_LANG_LOCK_WRONGTYPE"]
        self.assertEqual(len(svc_blocking), 1, d2["findings"])

        # 常量在多个文件中有定义时，应发出 LOCK_KEY_UNVERIFIED 预警。
        (self.repo / "src" / "main" / "java" / "a").mkdir(parents=True)
        (self.repo / "src" / "main" / "java" / "b").mkdir(parents=True)
        (self.repo / "src" / "main" / "java" / "a" / "AmbigConst.java").write_text(
            "package a; public class AmbigConst { public static final String K = \"balanceMutationLock_\"; }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "b" / "AmbigConst.java").write_text(
            "package b; public class AmbigConst { public static final String K = \"safe_other_lock_\"; }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "AmbigCaller.java").write_text(
            "class AmbigCaller { void run(String id) { redissonClient.getLock(AmbigConst.K + id); } }\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "ambiguous multi-file constant")

        proc3 = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        d3 = json.loads(proc3.stdout)
        ambig_caller_findings = [f for f in d3["findings"] if f["path"].endswith("AmbigCaller.java")]
        self.assertEqual([(f["severity"], f["rule"]) for f in ambig_caller_findings], [("WARN", "LOCK_KEY_UNVERIFIED")], d3["findings"])

    def test_spring_transactional_record_inner_enum_oneline_alias_helper_and_no_legacy_misattribution(self):
        # 覆盖事务注解、名为 record 的变量、内部枚举及单行方法的组合。
        (self.repo / "src" / "main" / "java" / "SpringCases.java").write_text(
            "class SpringCases {\n"
            "  enum Mode { A, B }\n"
            "  private final String lockKey = \"safe_default_key_\";\n"
            "  @Transactional(rollbackFor = Exception.class)\n"
            "  public void safeBill(String billId) {\n"
            "    String lockKey = \"bill_audit_lock:\" + billId;\n"
            "    redissonClient.getLock(lockKey);\n"
            "  }\n"
            "  @Transactional(rollbackFor = Exception.class)\n"
            "  public void badBalance(String orderId, Object record) {\n"
            "    String lockKey = \"balanceMutationLock_\" + orderId;\n"
            "    if (record != null) {\n"
            "      redissonClient.getLock(lockKey);\n"
            "    }\n"
            "  }\n"
            "  @Transactional(rollbackFor = Exception.class)\n"
            "  public void doWithLock(String lockKey, Runnable r) { redissonClient.getLock(lockKey); }\n"
            "  void badOneLine(String id) { String k = \"balanceMutationLock_\" + id; redissonClient.getLock(k); }\n"
            "  void paramOneLine(String lockKey) { redissonClient.getLock(lockKey); }\n"
            "}\n",
            encoding="utf-8",
        )
        # 内部枚举解析继承或未知字段时，应隔离同级方法的局部变量。
        (self.repo / "src" / "main" / "java" / "InnerEnumLeak.java").write_text(
            "class InnerEnumLeak extends BaseLock {\n"
            "  enum Mode { A, B }\n"
            "  void legalBalance(String id) { String badKey = \"balanceMutationLock_\" + id; ops.setIfAbsent(badKey, \"1\"); }\n"
            "  void safePeer(String id) { String safeKey = \"safe_peer_lock_\" + id; redissonClient.getLock(safeKey); }\n"
            "  void unverifiedInheritedBad() { redissonClient.getLock(badKey); }\n"
            "  void unverifiedInheritedSafe() { redissonClient.getLock(safeKey); }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "spring annotations, record var, inner enum, one-line methods")

        proc1 = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc1.returncode, 2, proc1.stdout)
        d1 = json.loads(proc1.stdout)
        sp_wt = {f["line"] for f in d1["findings"] if f["path"].endswith("SpringCases.java") and f["rule"] == "CROSS_LANG_LOCK_WRONGTYPE"}
        sp_unv = {f["line"] for f in d1["findings"] if f["path"].endswith("SpringCases.java") and f["rule"] == "LOCK_KEY_UNVERIFIED"}
        # 第 13 行和第 18 行的调用应被阻断。
        # 第 17 行和第 19 行的动态参数应发出 LOCK_KEY_UNVERIFIED 预警。
        self.assertTrue({13, 18}.issubset(sp_wt), d1["findings"])
        self.assertEqual(sp_unv, {17, 19}, d1["findings"])
        # InnerEnumLeak 的第 5、6 行均应发出 LOCK_KEY_UNVERIFIED 预警。
        enum_blk = [f for f in d1["findings"] if f["path"].endswith("InnerEnumLeak.java") and f["severity"] == "BLOCKING"]
        enum_unv = {f["line"] for f in d1["findings"] if f["path"].endswith("InnerEnumLeak.java") and f["rule"] == "LOCK_KEY_UNVERIFIED"}
        self.assertEqual(enum_blk, [], d1["findings"])
        self.assertEqual(enum_unv, {5, 6}, d1["findings"])

        # 跨文件类字段别名应追溯到 SvcConst2.SVC_KEY 并阻断调用。
        # 旧常量和旧调用属于原有代码，新增的合法字符串锁应通过。
        # 同文件辅助方法的锁类型无法核实时应给出预警。
        (self.repo / "src" / "main" / "java" / "SvcConst2.java").write_text(
            "public class SvcConst2 {\n"
            "  public static final String SVC_KEY = \"safe_v1_\";\n"
            "  void ok(String id) { ops.setIfAbsent(SVC_KEY + id, \"1\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "AliasCaller.java").write_text(
            "class AliasCaller {\n"
            "  private static final String PREFIX = \"biz:\" + SvcConst2.SVC_KEY;\n"
            "  void run(String id) { redissonClient.getLock(PREFIX + id); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "LegacyConst.java").write_text(
            "public class LegacyConst { public static final String LEG_KEY = \"balanceMutationLock_\"; }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "LegacyCaller.java").write_text(
            "class LegacyCaller { void old(String id) { redissonClient.getLock(LegacyConst.LEG_KEY + id); } }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "SameFileDebt.java").write_text(
            "class SameFileDebt {\n"
            "  void oldBad(String id) { redissonClient.getLock(\"balanceMutationLock_\" + id); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "HelperMix.java").write_text(
            "class HelperMix {\n"
            "  void legalSetnx(String id) { ops.setIfAbsent(\"safe_key_\" + id, \"1\"); }\n"
            "  void doWithLock(String lockName, Runnable r) { redissonClient.getLock(lockName); }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "setup alias, legacy debt, and helper mix")

        # 在同一临时提交中应用多项变更，再逐文件检查门禁结果。
        (self.repo / "src" / "main" / "java" / "SvcConst2.java").write_text(
            "public class SvcConst2 {\n"
            "  public static final String SVC_KEY = \"balanceMutationLock_\";\n"
            "  void ok(String id) { ops.setIfAbsent(SVC_KEY + id, \"1\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "NewSafeConst.java").write_text(
            "public class NewSafeConst {\n"
            "  public static final String LEG_KEY = \"balanceMutationLock_\";\n"
            "  void ok(String id) { ops.setIfAbsent(LEG_KEY + id, \"1\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "SameFileDebt.java").write_text(
            "class SameFileDebt {\n"
            "  void oldBad(String id) { redissonClient.getLock(\"balanceMutationLock_\" + id); }\n"
            "  void newGood(String id) {\n"
            "    String k = \"balanceMutationLock_\" + id;\n"
            "    ops.setIfAbsent(k, \"1\");\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "main" / "java" / "HelperMix.java").write_text(
            "class HelperMix {\n"
            "  void legalSetnx(String id) { ops.setIfAbsent(\"safe_key_\" + id, \"1\"); }\n"
            "  void doWithLock(String lockName, Runnable r) { redissonClient.getLock(lockName); }\n"
            "  void riskyCall(String id, Runnable r) {\n"
            "    doWithLock(\"balanceMutationLock_\" + id, r);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "test alias BLOCKING, no legacy misattribution, and helper WARN")

        proc2 = subprocess.run(
            [*self.balance_gate_cmd, "--base", "HEAD~1", "--head", "HEAD", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc2.returncode, 2, proc2.stdout)
        d2 = json.loads(proc2.stdout)
        by_file = {}
        for f in d2["findings"]:
            by_file.setdefault(pathlib.Path(f["path"]).name, []).append((f["severity"], f["rule"]))
        # AliasCaller 引用了变更后的 SvcConst2 锁键，应被阻断。
        self.assertIn(("BLOCKING", "CROSS_LANG_LOCK_WRONGTYPE"), by_file.get("SvcConst2.java", []), by_file)
        # NewSafeConst 的同名常量用于合法字符串锁，应通过。
        self.assertEqual(by_file.get("NewSafeConst.java", []), [], by_file)
        # SameFileDebt 新增的方法使用合法字符串锁，应通过。
        self.assertEqual(by_file.get("SameFileDebt.java", []), [], by_file)
        # HelperMix 的辅助方法调用须人工核实，应发出预警。
        self.assertIn(("WARN", "LOCK_KEY_SOURCE_CHANGED"), by_file.get("HelperMix.java", []), by_file)


    def test_merges_config_with_repeated_string_lock_keys(self):
        lock_file = self.repo / "src" / "main" / "java" / "BalanceLocks.java"
        lock_file.write_text(
            "class BalanceLocks {\n"
            "  void lock(String id) {\n"
            '    redissonClient.getLock("configuredLock_" + id);\n'
            '    redissonClient.getLock("balanceMutationLock_" + id);\n'
            '    redissonClient.getLock("additionalLock_" + id);\n'
            '    redissonClient.getLock("independentLock_" + id);\n'
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        args = ["--base", "HEAD", "--head", "WORKTREE", "--json"]
        proc = subprocess.run(
            [*self.gate_cmd, *args], capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout or proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["blocking_count"], 0)

        self.gate_config.write_text(
            json.dumps({"string_lock_keys": ["configuredLock"]}), encoding="utf-8",
        )
        proc = subprocess.run(
            [*self.balance_gate_cmd, "--string-lock-key", "additionalLock", *args],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, proc.stdout or proc.stderr)
        findings = json.loads(proc.stdout)["findings"]
        self.assertEqual(
            {f["line"] for f in findings if f["rule"] == "CROSS_LANG_LOCK_WRONGTYPE"},
            {3, 4, 5},
            findings,
        )


class TestEnumerateSharedWriters(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name)
        self.script = copy_workspace_script(ENUM_SCRIPT, self.workspace)
        self.config = self.script.with_name("repos.json")

    def run_enum(self, *args):
        return subprocess.run(
            [sys.executable, str(self.script), "--resource", "account_balance", "--json", *args],
            cwd=self.script.parent, capture_output=True, text=True, encoding="utf-8",
        )

    def test_configured_repos_report_writers_locks_and_ref_fallback(self):
        fixtures = {
            "order-service": (
                "Java", "BalanceWriter.java", "origin/master",
                'class BalanceWriter {\n'
                '  void acquire(String id) { redissonClient.getLock("balanceMutationLock_" + id); }\n'
                + "\n" * 9
                + '  void deduct(AccountBalanceModel model, int amount) { model.deductBalance(amount); }\n'
                '}\n',
            ),
            "billing-go": (
                "Go", "balance.go", "origin/main",
                'package billing\n'
                'func freeze(id string, amount int) {\n'
                '  redis.SetNX("balanceMutationLock_" + id, "1")\n'
                '  db.Table("account_balance").Update("frozen_amount", amount)\n'
                '}\n',
            ),
            "legacy-php": (
                "PHP", "balance.php", "origin/main",
                "<?php\n"
                "$redis->set('balanceMutationLock_' . $id, '1', ['NX']);\n"
                "$db->table('account_balance')->update(['balance' => $balance]);\n",
            ),
        }
        repos = []
        for alias, (language, filename, ref, source) in fixtures.items():
            path = pathlib.Path(language.lower()) / alias
            repos.append({"alias": alias, "language": language, "path": path.as_posix()})
            repo = self.workspace / "clones" / path
            init_git_repo(repo)
            (repo / filename).write_text(source, encoding="utf-8")
            if language == "Go":
                (repo / "balance_log.go").write_text(
                    'package billing\nconst logTable = "account_balance_log"\n', encoding="utf-8",
                )
            git(repo, "add", ".")
            git(repo, "commit", "-m", "写入方样例")
            git(repo, "update-ref", f"refs/remotes/{ref}", "HEAD")

        self.config.write_text(json.dumps({"code_root": "clones", "repos": repos}), encoding="utf-8")
        proc = self.run_enum("--resource", "balanceMutationLock", "--strict")
        self.assertEqual(proc.returncode, 0, proc.stdout or proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["repos_scanned"], 3)
        self.assertEqual(report["skipped_repos"], [])
        table = report["resources"]["account_balance"]
        lock = report["resources"]["balanceMutationLock"]
        self.assertEqual(set(table["langs_with_writes"]), {"Java", "Go", "PHP"})
        self.assertEqual(table["total_files"], 3, table["entries"])
        self.assertEqual(table["total_write_files"], 3, table["entries"])
        self.assertIn("AccountBalanceModel", table["search_terms"])
        self.assertEqual(
            {entry["repo"]: (entry["files"][0]["file"], entry["ref"]) for entry in table["entries"]},
            {alias: (filename, ref) for alias, (_, filename, ref, _) in fixtures.items()},
        )
        self.assertEqual(lock["locks_by_lang"], {
            "Go": ["redis_string_setnx"],
            "Java": ["redisson_rlock_hash"],
            "PHP": ["redis_string_setnx"],
        })
        self.assertTrue(any("WRONGTYPE" in warning for warning in lock["warnings"]), lock["warnings"])

        alternate = self.config.with_name("alternate.json")
        alternate.write_text(json.dumps({"code_root": "missing", "repos": repos}), encoding="utf-8")
        proc = self.run_enum(
            "--config", alternate.name, "--code-root", "clones", "--repos", "billing-go", "--strict",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout or proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["resources"]["account_balance"]["langs_with_writes"], ["Go"])

    def test_missing_and_invalid_configs_return_errors(self):
        proc = self.run_enum()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("仓库配置", proc.stderr)
        self.assertIn("repos.example.json", proc.stderr)
        self.assertEqual(proc.stdout, "")

        for content, detail in (
            ("{", "JSON"),
            ('{"code_root": "clones", "repos": []}', "repos"),
        ):
            with self.subTest(content=content):
                self.config.write_text(content, encoding="utf-8")
                proc = self.run_enum()
                self.assertEqual(proc.returncode, 2)
                self.assertIn("仓库配置", proc.stderr)
                self.assertIn(detail, proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_missing_repo_is_reported_and_unknown_alias_is_rejected(self):
        self.config.write_text(json.dumps({
            "code_root": "clones",
            "repos": [{"alias": "order-service", "language": "Java", "path": "order-service"}],
        }), encoding="utf-8")
        proc = self.run_enum("--strict")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual([item["repo"] for item in report["skipped_repos"]], ["order-service"])
        self.assertIn("路径不存在", report["skipped_repos"][0]["reason"])

        proc = self.run_enum("--repos", "unknown-service")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("未知的 --repos 仓库别名", proc.stderr)
        self.assertIn("unknown-service", proc.stderr)


class TestKbSync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name)
        self.script = copy_workspace_script(KB_SYNC_SCRIPT, self.workspace)

    def make_kb(self, docs: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
        base = docs / "30-事实基线与研究" / "10-事实基线"
        domains = docs / "20-项目与系统导航" / "业务域"
        (base / "账户管理").mkdir(parents=True)
        domains.mkdir(parents=True)
        (base / "账户管理" / "余额.md").write_text("# 余额\n", encoding="utf-8")
        (base / "账户管理" / "退款.md").write_text("# 退款\n", encoding="utf-8")
        (base / "README.md").write_text("# 目录\n", encoding="utf-8")
        (base / "00-业务全链路总览.md").write_text("# 全链路\n", encoding="utf-8")
        (base / "事实基线总表.md").write_text("- [退款](账户管理/退款.md)\n", encoding="utf-8")
        (domains / "账户.md").write_text(
            "## 场景正文\n| 场景 | 文档 |\n|---|---|\n"
            "| 余额 | [余额](../../30-事实基线与研究/10-事实基线/账户管理/余额.md) |\n",
            encoding="utf-8",
        )
        return base, domains

    def run_kb(self, *args):
        return subprocess.run(
            [sys.executable, str(self.script), "--json", *args],
            cwd=self.script.parent, capture_output=True, text=True, encoding="utf-8",
        )

    def test_default_workspace_docs_pass(self):
        self.make_kb(self.workspace / "docs")
        proc = self.run_kb()
        self.assertEqual(proc.returncode, 0, proc.stdout or proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {
            "pass": True,
            "checked_fact_docs": 2,
            "orphans": [],
            "duplicate_primary_owners": {},
            "broken_links": [],
            "reverse_manifest_refs": [],
        })

    def test_custom_docs_reports_four_violations(self):
        docs = self.workspace / "custom-docs"
        base, domains = self.make_kb(docs)
        (base / "账户管理" / "孤儿.md").write_text("# 孤儿\n", encoding="utf-8")
        (base / "账户管理" / "退款.md").write_text(
            "# 退款\n见 60-评审与验证记录/changes/demo.md\n", encoding="utf-8",
        )
        (domains / "资金.md").write_text(
            "## 场景正文\n| 场景 | 文档 |\n|---|---|\n"
            "| 余额 | [余额](../../30-事实基线与研究/10-事实基线/账户管理/余额.md) |\n"
            "| 归档 | [归档](../../30-事实基线与研究/10-事实基线/不存在.md) |\n",
            encoding="utf-8",
        )
        proc = self.run_kb("--docs", str(docs))
        self.assertEqual(proc.returncode, 2, proc.stdout or proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["pass"])
        self.assertEqual(data["orphans"], ["账户管理/孤儿.md"])
        self.assertEqual(data["duplicate_primary_owners"], {"账户管理/余额.md": ["账户", "资金"]})
        self.assertEqual(len(data["broken_links"]), 1, data["broken_links"])
        self.assertIn("不存在.md", data["broken_links"][0])
        self.assertEqual(data["reverse_manifest_refs"], ["账户管理/退款.md"])

    def test_missing_docs_returns_error(self):
        proc = self.run_kb("--docs-root", str(self.workspace / "missing"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("知识库目录缺失", json.loads(proc.stdout)["error"])


if __name__ == "__main__":
    unittest.main()
