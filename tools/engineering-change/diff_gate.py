#!/usr/bin/env python3
"""实现后 Diff 范围与静态红线确定性门禁脚本（人工与 AI Coding 同标准）。

用途：
  对单个业务仓执行真实 Diff 确定性机检（默认采用三点法 `base...head` 精准比较 merge-base 到本分支改动，
  避免 `origin/master` 前进后反向污染；同时强制关闭 `core.quotepath` 支持中文路径）：
  1. 范围门禁：黑名单路径（BLOCKING）、超白名单预警/阻断、仓内私加过程文档、非迁移目录夹带临时 `.sql`；
     WORKTREE 模式下同步扫描未跟踪新文件（`git ls-files --others --exclude-standard`）。
  2. 静态红线门禁（检查新增 `+` 行、跨行涉及 `+` 行的 SQL/锁调用，以及仅修改锁键常量源的反向触发）：
     - `INSERT IGNORE` / 多行或反引号 no-op `ON DUPLICATE KEY UPDATE col = col`（不误杀 `` `cnt` = `cnt` + 1 `` 等算术累加）
     - Redisson `.forceUnlock(`
     - 跨语言 String 锁键误用 Redisson `getLock`/`getFairLock`/`getReadWriteLock`：
       支持多行调用、仅改跨行参数行、嵌套括号、`.replace()`/`.concat()` 接收者解析、跨行拼接常量、
       注释/字符串屏蔽、基于花括号栈的精准类体/方法作用域/形参识别（免疫 `@Transactional(rollbackFor = Exception.class)`、
       `record` 变量、内部类/枚举与单行方法）、同文件与跨文件 `Class.CONST` / 类字段中转别名 / `import static` 递归解析、
       `STAGED` (`--cached`) 与 `WORKTREE` (`--untracked`) 隔离，以及导出锁键常量（按类名+依赖归属核实，不误归因无关历史债）反向追踪；
       `MATCH` 仅在来源唯一且确认命中时触发 `BLOCKING`，凡存在未解析变量、形参或歧义一律降级为 `WARN · LOCK_KEY_UNVERIFIED`
     - 新增 `FOR UPDATE` 行锁预警
     - Java `.unlock()` 附近非删除行缺少 `isHeldByCurrentThread()` 保护预警
     - 生产日志（Java `log/logger`、Go `log.Infof`、PHP `Log::info`）疑含未脱敏敏感字段预警
     - Playwright/Cucumber E2E（含 `e2e/`/`playwright/`/`steps/`/`support/`/`pages/`/`*.spec.*`）固定 `waitForTimeout(` 阻断
     - 生产 Java 新增 `System.out.print` 预警

可在脚本同目录的 gate-config.json 中登记字符串锁键，并用可重复的 --string-lock-key 补充。
返回码：0 = PASS（无 BLOCKING 违例）；2 = FAIL（存在 BLOCKING 违例或执行出错）。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import pathlib
import re
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TEST_PATH_RE = re.compile(
    r"(^|/)((test|tests|__tests__|spec)/|.*(Test|Spec)\.(java|kt|ts|js|py)$|.*_test\.(go|php)$)",
    re.I,
)
E2E_PATH_RE = re.compile(
    r"((^|/)(e2e|playwright|steps|support|pages)/.*\.(ts|tsx|js|mjs)$|\.spec\.(ts|tsx|js|mjs)$)",
    re.I,
)
STRAY_DOC_RE = re.compile(r"(^|/)(PLAN|TODO|NOTES|SCRATCH|AI_REVIEW|HANDOFF).*\.md$|^docs/", re.I)
ALLOWED_SQL_DIR_RE = re.compile(r"(^|/)(migration|migrations|flyway|liquibase|ddl|sql/release|test|tests)/", re.I)

GATE_CONFIG = pathlib.Path(__file__).resolve().with_name("gate-config.json")
DEFAULT_STRING_LOCK_KEYS: tuple[str, ...] = ()

# 显式拆分反引号列与无反引号列，禁止回溯误杀 `` `cnt` = `cnt` + 1 `` 或 `x_id = id`
NOOP_UPSERT_RE = re.compile(
    r"ON\s+DUPLICATE\s+KEY\s+UPDATE[\s\S]{0,120}?"
    r"(?:`(\w+)`\s*=\s*`\1`(?=\s*(?:,|;|</|\"|'|\)|$)|\s+`)"
    r"|(?<![\w`])(\w+)\s*=\s*\2(?=\s*(?:,|;|</|\"|'|`|\)|$)))",
    re.I,
)
LOCK_CALL_START_RE = re.compile(r"\.(getLock|getFairLock|getReadWriteLock)\s*\(")
STRING_LOCK_CODE_RE = re.compile(r"\b(setIfAbsent|SetNX|SETNX|tryAcquireStringLock)\s*\(", re.I)
STRING_LOCK_PHP_RE = re.compile(r"->\s*set\s*\([^)]*['\"]NX['\"]", re.I)
CLASS_DECL_RE = re.compile(
    r"(?<![.\w$])(?:class|interface|enum|record)\s+(?!(?:when|instanceof)\b)[A-Za-z_$][\w$]*"
)
STRING_LITERAL_RE = re.compile(r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'')

PURE_ID_GETTERS = {
    "getId", "getOrderId", "getBillId", "getOrderNo", "getBillNo", "getMemberId",
}
STATIC_UTIL_RECEIVERS = {
    "this", "String", "Long", "Integer", "Objects", "Optional",
}
IGNORED_LOCK_TOKENS = {
    "id", "orderId", "billId", "userId", "memberId", "merchantId", "tenantId",
    "orderNo", "billNo", "bizId", "bizNo", "tradeNo", "payNo",
    "valueOf", "format", "toString", "trim", "concat", "append", "replace",
    *PURE_ID_GETTERS,
    *STATIC_UTIL_RECEIVERS,
}

PII_LOG_CALL_RE = re.compile(
    r"\b(log|logger|LOG|LOGGER|Log)\s*(\.|::|->)\s*(info|debug|warn|warning|error|record|write)\w*\s*\(",
    re.I,
)
PII_FIELD_RE = re.compile(
    r"(idCard|id_card|bankCard|bank_card|mobile|phone|certNo|cert_no)",
    re.I,
)
PII_SAFE_RE = re.compile(
    r"\b(mask\w*|desensit\w*|encrypt\w*|hash\w*|md5|sha\d*|len|length)\b",
    re.I,
)


def run_git(repo: pathlib.Path, *args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr


def match_any_glob(path_str: str, patterns: list[str]) -> bool:
    norm = path_str.replace("\\", "/")
    return any(fnmatch.fnmatch(norm, p.strip()) for p in patterns if p.strip())


def parse_diff_header_path(line: str) -> str:
    m = re.match(r'^diff --git (?:"a/.*?"|a/.*?) (?:"b/(.*?)"|b/(.*))$', line)
    if m:
        return (m.group(1) or m.group(2) or "").strip()
    return line


def parse_diff(diff_text: str) -> list[dict]:
    files: list[dict] = []
    cur_file = None
    cur_hunk_lines: list[tuple[str, int, str]] = []
    new_lno = 0
    in_hunk = False

    def flush_hunk():
        nonlocal cur_hunk_lines
        if cur_file is not None and cur_hunk_lines:
            cur_file["hunks"].append(cur_hunk_lines)
        cur_hunk_lines = []

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            flush_hunk()
            in_hunk = False
            fp = parse_diff_header_path(line)
            cur_file = {"path": fp, "is_new_file": False, "is_deleted": False, "hunks": []}
            files.append(cur_file)
        elif not in_hunk and line.startswith("new file mode "):
            if cur_file is not None:
                cur_file["is_new_file"] = True
        elif not in_hunk and line.startswith("deleted file mode "):
            if cur_file is not None:
                cur_file["is_deleted"] = True
        elif not in_hunk and line.startswith("+++ "):
            if cur_file is not None and line != "+++ /dev/null":
                raw = line[4:].strip().strip('"')
                if raw.startswith("b/"):
                    cur_file["path"] = raw[2:]
        elif not in_hunk and line.startswith("--- "):
            continue
        elif line.startswith("@@ "):
            flush_hunk()
            in_hunk = True
            m = re.search(r"\+(\d+)(?:,\d+)?", line)
            new_lno = int(m.group(1)) if m else 1
        elif cur_file is not None and in_hunk:
            if line.startswith("+"):
                cur_hunk_lines.append(("+", new_lno, line[1:]))
                new_lno += 1
            elif line.startswith("-"):
                cur_hunk_lines.append(("-", new_lno, line[1:]))
            elif line.startswith(" "):
                cur_hunk_lines.append((" ", new_lno, line[1:]))
                new_lno += 1
    flush_hunk()
    return files


def read_target_file(repo: pathlib.Path, head: str, fp: str) -> str:
    if head == "WORKTREE":
        p = repo / fp
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    if head == "STAGED":
        rc, out, _ = run_git(repo, "show", f":{fp}")
        return out if rc == 0 else ""
    rc, out, _ = run_git(repo, "show", f"{head}:{fp}")
    return out if rc == 0 else ""


def strip_comments_preserve_lines(content: str) -> str:
    """将字符串外的行注释和块注释替换为空格，保留原始长度和换行位置。"""
    out: list[str] = []
    n = len(content)
    i = 0
    in_str: str | None = None
    escaped = False
    while i < n:
        ch = content[i]
        if in_str:
            out.append(ch)
            if ch == "\n":
                in_str = None
                escaped = False
            elif escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            i += 1
        else:
            if ch in ('"', "'"):
                in_str = ch
                out.append(ch)
                i += 1
            elif ch == "/" and i + 1 < n and content[i + 1] == "/":
                while i < n and content[i] != "\n":
                    out.append(" ")
                    i += 1
            elif ch == "/" and i + 1 < n and content[i + 1] == "*":
                out.append(" ")
                out.append(" ")
                i += 2
                while i < n:
                    if content[i] == "*" and i + 1 < n and content[i + 1] == "/":
                        out.append(" ")
                        out.append(" ")
                        i += 2
                        break
                    out.append("\n" if content[i] == "\n" else " ")
                    i += 1
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def mask_string_literals_same_len(clean_content: str) -> str:
    """用空格屏蔽字符串字面量内容，保留原始长度和换行位置。"""
    out: list[str] = []
    n = len(clean_content)
    i = 0
    in_str: str | None = None
    escaped = False
    while i < n:
        ch = clean_content[i]
        if in_str:
            if ch == "\n":
                out.append("\n")
                in_str = None
                escaped = False
            elif escaped:
                out.append(" ")
                escaped = False
            elif ch == "\\":
                out.append(" ")
                escaped = True
            elif ch == in_str:
                out.append(ch)
                in_str = None
            else:
                out.append(" ")
            i += 1
        else:
            if ch in ('"', "'"):
                in_str = ch
                out.append(ch)
            else:
                out.append(ch)
            i += 1
    return "".join(out)


def _extract_string_literals(expr: str) -> list[str]:
    """按配对引号提取字符串字面量，空字符串也单独匹配。"""
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in STRING_LITERAL_RE.finditer(expr)]


def _has_safe_string_lock(clean_content: str, masked_content: str) -> bool:
    """识别代码中的字符串锁调用，忽略日志等字符串中出现的方法名。"""
    return bool(STRING_LOCK_CODE_RE.search(masked_content) or STRING_LOCK_PHP_RE.search(clean_content))


def _is_class_decl_header(header: str) -> bool:
    """检查左花括号前的声明头是否在圆括号之外声明了类、接口、枚举或 record。

    注解参数中的 Exception.class 和条件中的 record 变量都不算类型声明。
    """
    outside_parens: list[str] = []
    depth = 0
    for ch in header:
        if ch == "(":
            depth += 1
            outside_parens.append(" ")
        elif ch == ")":
            depth = max(0, depth - 1)
            outside_parens.append(" ")
        elif depth == 0:
            outside_parens.append(ch)
        else:
            outside_parens.append(" ")
    return bool(CLASS_DECL_RE.search("".join(outside_parens)))


def extract_lock_calls_from_lines(lines: list[str], start_idx: int) -> list[tuple[str, str, int]]:
    """从 lines[start_idx] 提取括号配对的 Redisson 加锁调用，忽略注释和字符串中的同名文本。

    返回方法名、参数表达式和结束行的下标。
    """
    first_line = lines[start_idx]
    if not LOCK_CALL_START_RE.search(first_line):
        return []
    window = lines[start_idx : start_idx + 7]
    offsets: list[tuple[int, int, int]] = []
    pos = 0
    for i, ln in enumerate(window):
        seg_end = pos + len(ln)
        offsets.append((pos, seg_end, start_idx + i))
        pos = seg_end + 1
    joined_raw = "\n".join(window)
    joined = strip_comments_preserve_lines(joined_raw)
    joined_masked = mask_string_literals_same_len(joined)
    first_len = len(first_line)

    calls: list[tuple[str, str, int]] = []
    for m in LOCK_CALL_START_RE.finditer(joined_masked):
        if m.start() >= first_len:
            break
        method = m.group(1)
        idx = m.end()
        depth = 1
        in_str: str | None = None
        escaped = False
        while idx < len(joined) and depth > 0:
            ch = joined[idx]
            if in_str:
                if ch == "\n":
                    in_str = None
                    escaped = False
                elif escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
            idx += 1
        arg_expr = joined[m.end() : idx].strip()
        end_line_idx = start_idx
        for s_off, e_off, li in offsets:
            if s_off <= idx <= e_off:
                end_line_idx = li
                break
        calls.append((method, arg_expr, end_line_idx))
    return calls


def _strip_string_literals(expr: str) -> str:
    return re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', expr)


def _line_end_offset(content: str, lno: int) -> int:
    """返回第 lno 行末尾之后的字符偏移，行号从 1 开始。"""
    if lno <= 0:
        return 0
    pos = 0
    for _ in range(lno):
        nl = content.find("\n", pos)
        if nl == -1:
            return len(content)
        pos = nl + 1
    return pos


def _brace_header_before(masked: str, brace_pos: int) -> str:
    """从 brace_pos 向前提取声明头，遇到前一个分号或花括号即停止。"""
    i = brace_pos - 1
    while i >= 0 and masked[i] not in ";{}":
        i -= 1
    return masked[i + 1 : brace_pos]


def _extract_method_param_names(header: str) -> set[str]:
    """从方法声明头的最后一对圆括号中提取形参名。"""
    rp = header.rfind(")")
    if rp == -1:
        return set()
    depth = 1
    lp = rp - 1
    while lp >= 0 and depth > 0:
        if header[lp] == ")":
            depth += 1
        elif header[lp] == "(":
            depth -= 1
        lp -= 1
    if depth != 0:
        return set()
    param_str = header[lp + 2 : rp].strip()
    if not param_str:
        return set()
    parts: list[str] = []
    buf: list[str] = []
    angle = 0
    paren = 0
    for ch in param_str:
        if ch == "<":
            angle += 1
        elif ch == ">":
            angle = max(0, angle - 1)
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == "," and angle == 0 and paren == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())

    names: set[str] = set()
    for p in parts:
        m = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[\s*\])?\s*$", p)
        if m:
            names.add(m.group(1))
    return names


def _find_enclosing_method_context(
    clean_content: str,
    masked: str,
    call_lno: int,
    stop_before_lock_call: bool = True,
) -> tuple[str, set[str], int, int]:
    """用花括号栈定位调用所在方法、形参、外层类型和方法的左花括号。

    遇到 call_lno 上的加锁调用时可在调用前停止，保留单行方法的作用域。
    """
    line_start = _line_end_offset(masked, call_lno - 1)
    line_end = _line_end_offset(masked, call_lno)
    end_off = line_end
    if stop_before_lock_call:
        line_seg = masked[line_start:line_end]
        lock_matches = list(LOCK_CALL_START_RE.finditer(line_seg))
        if lock_matches:
            end_off = line_start + lock_matches[-1].start()

    brace_stack: list[tuple[int, bool]] = []
    for i, ch in enumerate(masked[:end_off]):
        if ch == "{":
            hdr = _brace_header_before(masked, i)
            brace_stack.append((i, _is_class_decl_header(hdr)))
        elif ch == "}" and brace_stack:
            brace_stack.pop()

    if not brace_stack:
        return clean_content[:end_off], set(), -1, -1

    # 查找栈中最内层类型的左花括号。
    class_idx = -1
    for idx, (_, is_cls) in enumerate(brace_stack):
        if is_cls:
            class_idx = idx

    if class_idx >= 0:
        class_bpos = brace_stack[class_idx][0]
        if class_idx + 1 < len(brace_stack):
            method_bpos = brace_stack[class_idx + 1][0]
            hdr = _brace_header_before(masked, method_bpos)
            params = _extract_method_param_names(hdr)
            return clean_content[method_bpos:end_off], params, class_bpos, method_bpos
        return "", set(), class_bpos, -1

    method_bpos = brace_stack[0][0]
    hdr = _brace_header_before(masked, method_bpos)
    return clean_content[method_bpos:end_off], _extract_method_param_names(hdr), -1, method_bpos


def _extract_assignments_in_text(clean_text: str, ident: str, masked_text: str | None = None) -> list[str]:
    """提取代码中 ident 赋值的右侧表达式，忽略注释、字符串和其他对象的同名字段。"""
    masked = masked_text if masked_text is not None else mask_string_literals_same_len(clean_text)
    out: list[str] = []
    # 排除其他对象的同名字段赋值，同时允许通过 this 赋给当前实例字段。
    pat = re.compile(rf"(?:(?<!\.)|\bthis\.)\b{re.escape(ident)}\b\s*(?<![=!<>])=(?!=)\s*")
    for m in pat.finditer(masked):
        tail_raw = clean_text[m.end() : m.end() + 400]
        tail_masked = masked[m.end() : m.end() + 400]
        semi_idx = tail_masked.find(";")
        if semi_idx != -1:
            rhs = tail_raw[:semi_idx].strip()
        else:
            tlines = tail_raw.splitlines()
            if not tlines:
                continue
            acc = [tlines[0]]
            for nxt in tlines[1:5]:
                if acc[-1].rstrip().endswith("+") or nxt.lstrip().startswith("+"):
                    acc.append(nxt)
                else:
                    break
            rhs = "\n".join(acc).strip()
        if rhs:
            out.append(rhs)
    return out


def _extract_class_level_assignments(
    clean_content: str,
    masked: str,
    ident: str,
    target_class_bpos: int = -1,
) -> list[str]:
    """按花括号栈提取类型直属的字段或常量赋值，排除方法局部变量。"""
    pat = re.compile(rf"(?<!\.)\b{re.escape(ident)}\b\s*(?<![=!<>])=(?!=)\s*")
    matches = list(pat.finditer(masked))
    if not matches:
        return []

    target_positions = {m.start(): m for m in matches}
    brace_stack: list[tuple[int, bool]] = []
    out: list[str] = []
    n = len(masked)
    for i in range(n):
        ch = masked[i]
        if ch == "{":
            hdr = _brace_header_before(masked, i)
            brace_stack.append((i, _is_class_decl_header(hdr)))
        elif ch == "}" and brace_stack:
            brace_stack.pop()
        if i in target_positions:
            # 检查顶层赋值和类体中的直接赋值。给定所属类位置时匹配该位置。
            in_valid_class_body = (
                (not brace_stack)
                or (brace_stack[-1][1] and (target_class_bpos < 0 or brace_stack[-1][0] == target_class_bpos))
            )
            if in_valid_class_body:
                m = target_positions[i]
                tail_raw = clean_content[m.end() : m.end() + 400]
                tail_masked = masked[m.end() : m.end() + 400]
                semi_idx = tail_masked.find(";")
                if semi_idx != -1:
                    rhs = tail_raw[:semi_idx].strip()
                else:
                    tlines = tail_raw.splitlines()
                    if not tlines:
                        continue
                    acc = [tlines[0]]
                    for nxt in tlines[1:5]:
                        if acc[-1].rstrip().endswith("+") or nxt.lstrip().startswith("+"):
                            acc.append(nxt)
                        else:
                            break
                    rhs = "\n".join(acc).strip()
                if rhs:
                    out.append(rhs)
    return out


def _find_class_field_aliases(clean_content: str, masked: str, target_const: str) -> set[str]:
    """查找右侧引用 target_const 的类字段或常量，供后续追踪加锁参数。"""
    ref_re = re.compile(rf"\b{re.escape(target_const)}\b")
    assign_re = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?<![=!<>])=(?!=)\s*")
    matches = list(assign_re.finditer(masked))
    if not matches:
        return set()
    target_positions = {m.start(): m for m in matches}
    brace_stack: list[tuple[int, bool]] = []
    aliases: set[str] = set()
    for i, ch in enumerate(masked):
        if ch == "{":
            hdr = _brace_header_before(masked, i)
            brace_stack.append((i, _is_class_decl_header(hdr)))
        elif ch == "}" and brace_stack:
            brace_stack.pop()
        if i in target_positions and (not brace_stack or brace_stack[-1][1]):
            m = target_positions[i]
            tail_masked = masked[m.end() : m.end() + 400]
            semi_idx = tail_masked.find(";")
            rhs_masked = tail_masked[:semi_idx] if semi_idx != -1 else tail_masked.splitlines()[0]
            if ref_re.search(rhs_masked):
                aliases.add(m.group(1))
    return aliases


def _extract_assignments(clean_content: str, ident: str, call_lno: int | None = None) -> tuple[bool, list[str]]:
    """查找 ident 的赋值，返回是否被未赋值的形参遮蔽及候选右侧表达式。

    给定 call_lno 时，先查所属方法中调用之前的赋值，支持跨行声明及单行方法。
    形参无局部赋值时返回 (True, [])，否则可回查所属类型的直属字段。
    """
    masked = mask_string_literals_same_len(clean_content)
    if call_lno is not None:
        method_prefix, params, class_bpos, _ = _find_enclosing_method_context(clean_content, masked, call_lno)
        if method_prefix:
            local_hits = _extract_assignments_in_text(method_prefix, ident)
            if local_hits:
                return False, local_hits
        if ident in params:
            return True, []
        return False, _extract_class_level_assignments(clean_content, masked, ident, target_class_bpos=class_bpos)
    return False, _extract_class_level_assignments(clean_content, masked, ident)


def _find_class_const_files(
    repo: pathlib.Path,
    head: str,
    class_name: str,
    const_name: str,
    file_content: str,
) -> list[str]:
    """查找与 class_name 对应且给 const_name 赋值的源文件，排除相等比较。"""
    path_hint = f"*{class_name}.*"
    imp_m = re.search(
        rf"^\s*import\s+(?:static\s+)?([\w.]+\.{re.escape(class_name)})(?:\.\*|\.{re.escape(const_name)})?\s*;",
        file_content,
        re.M,
    )
    if imp_m:
        path_hint = f"*{imp_m.group(1).replace('.', '/')}.java"

    pat = rf"\b{re.escape(const_name)}\s*=([^=].*)?$"
    args = ["grep", "-I", "-l", "-E", pat]
    if head == "STAGED":
        args.insert(1, "--cached")
    elif head == "WORKTREE":
        args.insert(1, "--untracked")
    else:
        args.append(head)
    args.extend(["--", path_hint])
    rc, out, _ = run_git(repo, *args)
    if (rc != 0 or not out.strip()) and path_hint != f"*{class_name}.*":
        args[-1] = f"*{class_name}.*"
        rc, out, _ = run_git(repo, *args)
    if rc != 0 or not out.strip():
        return []

    files: list[str] = []
    prefix = f"{head}:"
    for line in out.splitlines():
        raw = line.strip()
        if not raw:
            continue
        if head not in ("WORKTREE", "STAGED") and raw.startswith(prefix):
            raw = raw[len(prefix):]
        if raw not in files and not TEST_PATH_RE.search(raw):
            files.append(raw)
    return files


def _eval_rhs_list(
    repo: pathlib.Path,
    head: str,
    rhs_list: list[str],
    clean_src_content: str,
    string_lock_keys: tuple[str, ...],
    depth: int,
    visited: set[str],
    call_lno: int | None = None,
) -> tuple[str, list[str]]:
    """解析候选赋值表达式。解析结果相互矛盾时返回 UNRESOLVED，由门禁发出预警。"""
    verdicts: list[tuple[str, list[str]]] = []
    for rhs in rhs_list:
        direct_match = next((k for k in string_lock_keys if k in rhs), None)
        if direct_match is not None:
            verdicts.append(("MATCH", [direct_match]))
            continue
        rhs_lits = _extract_string_literals(rhs)
        sub_status, sub_lits = _resolve_expr_tokens(
            repo, head, rhs, clean_src_content, string_lock_keys, depth=depth + 1, visited=visited, call_lno=call_lno
        )
        if sub_status == "MATCH":
            verdicts.append(("MATCH", sub_lits))
        elif sub_status == "UNRESOLVED" or not (rhs_lits or sub_lits):
            verdicts.append(("UNRESOLVED", []))
        else:
            verdicts.append(("RESOLVED", rhs_lits + sub_lits))

    if not verdicts:
        return "UNRESOLVED", []
    statuses = {v[0] for v in verdicts}
    if statuses == {"MATCH"}:
        return "MATCH", verdicts[0][1]
    if "MATCH" in statuses and len(verdicts) > 1:
        return "UNRESOLVED", []
    if "UNRESOLVED" in statuses:
        return "UNRESOLVED", []
    all_lits = [lit for _, lits in verdicts for lit in lits]
    return ("RESOLVED", all_lits) if all_lits else ("UNRESOLVED", [])


def _resolve_class_const(
    repo: pathlib.Path,
    head: str,
    class_name: str,
    const_name: str,
    caller_clean_content: str,
    string_lock_keys: tuple[str, ...],
    depth: int,
    visited: set[str],
) -> tuple[str, list[str]]:
    key_id = f"{class_name}.{const_name}"
    if depth > 2 or key_id in visited:
        return "UNRESOLVED", []
    next_visited = visited | {key_id}

    files = _find_class_const_files(repo, head, class_name, const_name, caller_clean_content)
    if not files:
        return "UNRESOLVED", []

    per_file_rhs: list[tuple[str, str, list[str]]] = []
    for sf in files:
        sc_clean = strip_comments_preserve_lines(read_target_file(repo, head, sf))
        sc_masked = mask_string_literals_same_len(sc_clean)
        rhs_list = _extract_class_level_assignments(sc_clean, sc_masked, const_name)
        if rhs_list:
            per_file_rhs.append((sf, sc_clean, rhs_list))

    # 先确认常量来源只有一个文件，多个定义文件需要人工核实。
    if len(per_file_rhs) != 1:
        return "UNRESOLVED", []

    _, sc_clean, rhs_list = per_file_rhs[0]
    return _eval_rhs_list(repo, head, rhs_list, sc_clean, string_lock_keys, depth=depth, visited=next_visited)


def _resolve_local_ident(
    repo: pathlib.Path,
    head: str,
    ident: str,
    clean_file_content: str,
    string_lock_keys: tuple[str, ...],
    depth: int = 0,
    visited: set[str] | None = None,
    call_lno: int | None = None,
) -> tuple[str, list[str]]:
    visited = visited or set()
    if depth > 2 or ident in visited:
        return "UNRESOLVED", []
    next_visited = visited | {ident}

    is_param, rhs_list = _extract_assignments(clean_file_content, ident, call_lno=call_lno)
    if is_param:
        return "UNRESOLVED", []
    if rhs_list:
        return _eval_rhs_list(
            repo, head, rhs_list, clean_file_content, string_lock_keys, depth=depth, visited=next_visited, call_lno=call_lno
        )

    static_classes: list[str] = []
    for m in re.finditer(rf"^\s*import\s+static\s+[\w.]*\.([A-Za-z_]\w*)\.{re.escape(ident)}\s*;", clean_file_content, re.M):
        static_classes.append(m.group(1))
    if not static_classes:
        for m in re.finditer(r"^\s*import\s+static\s+[\w.]*\.([A-Za-z_]\w*)\.\*\s*;", clean_file_content, re.M):
            static_classes.append(m.group(1))

    if static_classes:
        verdicts: list[tuple[str, list[str]]] = []
        for cls in static_classes:
            st, lits = _resolve_class_const(
                repo, head, cls, ident, clean_file_content, string_lock_keys, depth=depth, visited=next_visited
            )
            if st != "UNRESOLVED":
                verdicts.append((st, lits))
        if len(verdicts) == 1:
            return verdicts[0]

    return "UNRESOLVED", []


def _resolve_expr_tokens(
    repo: pathlib.Path,
    head: str,
    expr: str,
    clean_file_content: str,
    string_lock_keys: tuple[str, ...],
    depth: int = 0,
    visited: set[str] | None = None,
    call_lno: int | None = None,
) -> tuple[str, list[str]]:
    """递归解析表达式里的变量和常量引用，检查无法确认来源的标识符或方法调用。"""
    stripped = _strip_string_literals(expr)
    collected_lits: list[str] = []
    any_unresolved = False

    # 检查 getPrefix() 等无法直接解析的方法调用，跳过已登记的工具方法和 ID 方法。
    for cm in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", stripped):
        fn = cm.group(1)
        if fn not in IGNORED_LOCK_TOKENS:
            any_unresolved = True

    # 到 ClassName 对应源文件中递归解析 ClassName.CONST 的赋值。
    consumed_spans: list[tuple[int, int]] = []
    for qm in re.finditer(r"\b([A-Z][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*\()", stripped):
        cls, const = qm.group(1), qm.group(2)
        consumed_spans.append(qm.span())
        if cls in IGNORED_LOCK_TOKENS or const in IGNORED_LOCK_TOKENS:
            continue
        st, lits = _resolve_class_const(
            repo, head, cls, const, clean_file_content, string_lock_keys, depth=depth, visited=visited or set()
        )
        if st == "MATCH":
            return "MATCH", lits
        if st == "UNRESOLVED":
            any_unresolved = True
        else:
            collected_lits.extend(lits)

    # 解析余下未带类名的标识符。
    for im in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*\()", stripped):
        s, e = im.span()
        if any(cs <= s and e <= ce for cs, ce in consumed_spans):
            continue
        ident = im.group(1)
        if ident in IGNORED_LOCK_TOKENS:
            continue
        if e < len(stripped) and stripped[e] == ".":
            after_dot = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", stripped[e:])
            if after_dot and after_dot.group(1) in PURE_ID_GETTERS:
                continue
        st, lits = _resolve_local_ident(
            repo, head, ident, clean_file_content, string_lock_keys, depth=depth, visited=visited, call_lno=call_lno
        )
        if st == "MATCH":
            return "MATCH", lits
        if st == "UNRESOLVED":
            any_unresolved = True
        else:
            collected_lits.extend(lits)

    if any_unresolved:
        return "UNRESOLVED", collected_lits
    return "RESOLVED", collected_lits


def check_lock_key_resolution(
    repo: pathlib.Path,
    head: str,
    fp: str,
    arg_expr: str,
    file_content: str,
    string_lock_keys: tuple[str, ...],
    call_lno: int | None = None,
) -> tuple[str, str]:
    """返回锁键解析结果和内容。MATCH 附命中前缀，SAFE_LITERAL 附字面量，UNVERIFIED 附待核实表达式。"""
    for k in string_lock_keys:
        if k in arg_expr:
            return "MATCH", k

    clean_content = strip_comments_preserve_lines(file_content)
    direct_lits = _extract_string_literals(arg_expr)
    status, resolved_lits = _resolve_expr_tokens(
        repo, head, arg_expr, clean_content, string_lock_keys, call_lno=call_lno
    )
    if status == "MATCH":
        return "MATCH", resolved_lits[0]
    if status == "UNRESOLVED":
        return "UNVERIFIED", arg_expr.strip()

    all_lits = direct_lits + resolved_lits
    meaningful = [lit for lit in all_lits if len(re.sub(r"%[sd]|[:_\-/\s%]", "", lit)) >= 3]
    if meaningful:
        return "SAFE_LITERAL", meaningful[0]
    return "UNVERIFIED", arg_expr.strip()


def _recover_defined_ident(clean_lines: list[str], lno: int) -> tuple[str | None, bool]:
    """从第 lno 行回溯赋值的标识符，最多向前查找未结束语句中的四行。

    返回标识符名称及其是否为可跨文件引用的常量形式。
    """
    idx = lno - 1
    if not (0 <= idx < len(clean_lines)):
        return None, False
    for back in range(0, 5):
        j = idx - back
        if j < 0:
            break
        ln = clean_lines[j]
        masked_ln = mask_string_literals_same_len(ln)
        if back > 0 and re.search(r"[;{}]", masked_ln):
            break
        m = re.search(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\s*(?<![=!<>])=(?!=)", masked_ln)
        if m:
            ident = m.group(1)
            is_const_style = bool(
                re.search(r"\b(static|const|public|protected)\b", masked_ln)
                or ident.isupper()
            )
            return ident, is_const_style
    return None, False


def _verify_cross_file_const_callers(
    repo: pathlib.Path,
    head: str,
    fp: str,
    const_name: str,
    string_lock_keys: tuple[str, ...],
) -> tuple[str, str, str] | None:
    """检查其他非测试文件是否把 src_cls.const_name 或其类字段别名传给 Redisson。"""
    g_args = ["grep", "-I", "-l", "-E", rf"\b{re.escape(const_name)}\b"]
    if head == "STAGED":
        g_args.insert(1, "--cached")
    elif head == "WORKTREE":
        g_args.insert(1, "--untracked")
    else:
        g_args.append(head)
    rc, out, _ = run_git(repo, *g_args)
    if rc != 0 or not out.strip():
        return None

    src_ext = pathlib.Path(fp).suffix.lower()
    src_cls = pathlib.Path(fp).stem
    require_src_cls = src_ext in (".java", ".kt") and bool(src_cls)
    src_cls_re = re.compile(rf"\b{re.escape(src_cls)}\b") if require_src_cls else None

    prefix = f"{head}:"
    for raw_line in out.splitlines():
        cand = raw_line.strip()
        if not cand:
            continue
        if head not in ("WORKTREE", "STAGED") and cand.startswith(prefix):
            cand = cand[len(prefix):]
        if cand == fp or TEST_PATH_RE.search(cand):
            continue
        cand_clean = strip_comments_preserve_lines(read_target_file(repo, head, cand))
        cand_masked = mask_string_literals_same_len(cand_clean)
        if not LOCK_CALL_START_RE.search(cand_masked):
            continue
        # Java 或 Kotlin 常量的调用方须引用来源类型。
        # 按来源类型区分当前常量与其他类的历史同名常量。
        if src_cls_re and not src_cls_re.search(cand_masked):
            continue

        # 同时追踪常量原名和调用文件中的类字段别名。
        alias_names = _find_class_field_aliases(cand_clean, cand_masked, const_name)
        ref_names = {const_name, *alias_names}
        ref_re = re.compile(r"\b(" + "|".join(re.escape(n) for n in ref_names) + r")\b")

        cand_lines = cand_clean.splitlines()
        for cidx in range(len(cand_lines)):
            if not cand_lines[cidx].strip():
                continue
            for method_name, arg_expr, _ in extract_lock_calls_from_lines(cand_lines, cidx):
                method_prefix, _, _, _ = _find_enclosing_method_context(cand_clean, cand_masked, cidx + 1)
                method_prefix_masked = mask_string_literals_same_len(method_prefix)
                arg_masked = mask_string_literals_same_len(arg_expr)
                if not (ref_re.search(arg_masked) or ref_re.search(method_prefix_masked)):
                    continue
                # 参数显式引用其他类的同名常量时，检查它是否也使用当前来源的别名。
                if require_src_cls:
                    qual_classes = re.findall(rf"\b([A-Z][A-Za-z0-9_]*)\.{re.escape(const_name)}\b", arg_masked)
                    if qual_classes and src_cls not in qual_classes and not any(
                        re.search(rf"\b{re.escape(a)}\b", arg_masked) for a in alias_names
                    ):
                        continue
                verdict, info = check_lock_key_resolution(
                    repo, head, cand, arg_expr, cand_clean, string_lock_keys, call_lno=cidx + 1
                )
                if verdict == "MATCH":
                    return (
                        "BLOCKING",
                        "CROSS_LANG_LOCK_WRONGTYPE",
                        f"修改跨语言 String 锁键常量 `{const_name}`（`{info}`），经核实流入 `{cand}:{cidx + 1}` 的 Redisson `{method_name}()`",
                    )
    return None


def _check_changed_lock_source_line(
    repo: pathlib.Path,
    head: str,
    fp: str,
    lno: int,
    file_content: str,
    matched_key: str,
    string_lock_keys: tuple[str, ...],
) -> tuple[str, str, str] | None:
    """新增行修改已登记的字符串锁键时，追踪依赖它的 Redisson 调用，包括调用本身未改动的情况。"""
    clean_content = strip_comments_preserve_lines(file_content)
    clean_lines = clean_content.splitlines()
    if not (1 <= lno <= len(clean_lines)) or matched_key not in clean_lines[lno - 1]:
        return None
    masked_content = mask_string_literals_same_len(clean_content)

    const_name, is_const_style = _recover_defined_ident(clean_lines, lno)
    _, _, _, def_method_bpos = _find_enclosing_method_context(
        clean_content, masked_content, lno, stop_before_lock_call=False
    )

    # 先检查同文件中依赖该常量的 Redisson 调用，避免关联无关的历史调用。
    has_redisson = bool(LOCK_CALL_START_RE.search(masked_content))
    same_file_unverified = False
    if has_redisson:
        same_file_ref_re: re.Pattern[str] | None = None
        if const_name:
            ref_names = {const_name}
            if is_const_style:
                ref_names |= _find_class_field_aliases(clean_content, masked_content, const_name)
            same_file_ref_re = re.compile(r"\b(" + "|".join(re.escape(n) for n in ref_names) + r")\b")

        for idx in range(len(clean_lines)):
            if not clean_lines[idx].strip():
                continue
            call_lno = idx + 1
            for method_name, arg_expr, _ in extract_lock_calls_from_lines(clean_lines, idx):
                method_prefix, _, _, call_method_bpos = _find_enclosing_method_context(
                    clean_content, masked_content, call_lno
                )
                verdict, info = check_lock_key_resolution(
                    repo, head, fp, arg_expr, clean_content, string_lock_keys, call_lno=call_lno
                )
                if verdict == "UNVERIFIED":
                    same_file_unverified = True
                    continue
                if verdict != "MATCH" or not const_name or not same_file_ref_re:
                    continue
                # 局部变量须在同一方法内先赋值再使用，类常量须被调用参数引用。
                if not is_const_style and (call_method_bpos != def_method_bpos or call_lno < lno):
                    continue
                arg_masked = mask_string_literals_same_len(arg_expr)
                mp_masked = mask_string_literals_same_len(method_prefix)
                if same_file_ref_re.search(arg_masked) or same_file_ref_re.search(mp_masked):
                    return (
                        "BLOCKING",
                        "CROSS_LANG_LOCK_WRONGTYPE",
                        f"修改/新增跨语言 String 锁键常量（`{info}`）流入本文件 Redisson `{method_name}()`，会触发 WRONGTYPE",
                    )

    # 可导出的常量还须检查跨文件引用，当前文件使用 setIfAbsent 也照常检查。
    if const_name and is_const_style:
        cross_hit = _verify_cross_file_const_callers(repo, head, fp, const_name, string_lock_keys)
        if cross_hit:
            return cross_hit

    # 确认当前文件使用字符串锁，且同文件没有待核实的 Redisson 调用时通过。
    if not same_file_unverified and _has_safe_string_lock(clean_content, masked_content):
        return None

    # 存在无法确认的 Redisson 调用时发出预警。
    if has_redisson:
        return (
            "WARN",
            "LOCK_KEY_SOURCE_CHANGED",
            f"本文件含 Redisson 锁（或未解析锁助手方法）且新增/修改跨语言 String 锁键字面量（`{matched_key}`），请核实未流入 Redisson RLock",
        )
    if const_name and is_const_style:
        return (
            "WARN",
            "LOCK_KEY_SOURCE_CHANGED",
            f"新增/修改跨语言 String 锁键常量 `{const_name}`（`{matched_key}`），须人工核实全部引用方使用 String SETNX 而非 Redisson RLock",
        )
    return (
        "WARN",
        "LOCK_KEY_SOURCE_CHANGED",
        f"新增/修改跨语言 String 锁键字面量（`{matched_key}`），本文件未见直接 SETNX 调用，须人工核实所有调用方未使用 Redisson RLock",
    )


def scan_diff(
    repo: pathlib.Path,
    base: str,
    head: str,
    whitelist: list[str],
    blacklist: list[str],
    strict_whitelist: bool,
    two_dot: bool = False,
    string_lock_keys: tuple[str, ...] = DEFAULT_STRING_LOCK_KEYS,
) -> dict:
    merge_base_sha = ""
    effective_base = base
    effective_head = head

    if head == "WORKTREE":
        rc_mb, out_mb, _ = run_git(repo, "merge-base", base, "HEAD")
        diff_base = out_mb.strip() if (rc_mb == 0 and out_mb.strip() and not two_dot) else base
        merge_base_sha = out_mb.strip()[:10] if rc_mb == 0 else ""
        rc, out, err = run_git(repo, "diff", "--unified=4", diff_base)
    elif head == "STAGED":
        effective_base = "HEAD"
        rc, out, err = run_git(repo, "diff", "--cached", "--unified=4")
    else:
        if two_dot:
            spec = f"{base}..{head}"
        else:
            rc_mb, out_mb, _ = run_git(repo, "merge-base", base, head)
            merge_base_sha = out_mb.strip()[:10] if rc_mb == 0 else ""
            spec = f"{base}...{head}"
        rc, out, err = run_git(repo, "diff", "--unified=4", spec)

    if rc != 0:
        return {"pass": False, "error": f"git diff failed: {err.strip()}", "findings": [], "files_changed": []}

    parsed = parse_diff(out)

    if head == "WORKTREE":
        rc_u, out_u, _ = run_git(repo, "ls-files", "--others", "--exclude-standard")
        if rc_u == 0 and out_u.strip():
            existing = {f["path"] for f in parsed}
            for ufp in out_u.splitlines():
                ufp = ufp.strip()
                if not ufp or ufp in existing:
                    continue
                p = repo / ufp
                if not p.is_file():
                    continue
                try:
                    raw_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                except Exception:
                    raw_lines = []
                parsed.append({
                    "path": ufp,
                    "is_new_file": True,
                    "is_deleted": False,
                    "hunks": [[("+", i + 1, ln) for i, ln in enumerate(raw_lines)]] if raw_lines else [],
                })

    findings: list[dict] = []
    seen_finding_keys: set[tuple[str, str, str, int | None]] = set()

    def add(severity: str, rule: str, path: str, line: int | None, detail: str):
        fk = (severity, rule, path, line)
        if fk in seen_finding_keys:
            return
        seen_finding_keys.add(fk)
        findings.append({
            "severity": severity,
            "rule": rule,
            "path": path,
            "line": line,
            "detail": detail,
        })

    for f in parsed:
        fp = f["path"]
        is_test = bool(TEST_PATH_RE.search(fp))
        is_e2e = bool(E2E_PATH_RE.search(fp))
        ext = pathlib.Path(fp).suffix.lower()

        # 检查变更路径范围。
        if blacklist and match_any_glob(fp, blacklist):
            add("BLOCKING", "BLACKLIST_HIT", fp, None, "改动触碰明确禁止修改的黑名单路径")
        if whitelist and not match_any_glob(fp, whitelist):
            sev = "BLOCKING" if strict_whitelist else "WARN"
            add(sev, "OUTSIDE_WHITELIST", fp, None, "改动路径超出变更白名单范围，需核查是否越界")
        if f["is_new_file"] and STRAY_DOC_RE.search(fp):
            add("WARN", "STRAY_REPO_DOC", fp, None, "业务仓库内新增过程文档（请确认是否应放在工作区 docs/）")
        if f["is_new_file"] and ext == ".sql" and not ALLOWED_SQL_DIR_RE.search(fp):
            add("BLOCKING", "TEMP_SQL_IN_REPO", fp, None, "非迁移/非测试目录夹带临时 .sql 文件")

        file_content_cache: str | None = None
        clean_lines_cache: list[str] | None = None

        def get_file_content() -> str:
            nonlocal file_content_cache
            if file_content_cache is None:
                file_content_cache = read_target_file(repo, head, fp)
            return file_content_cache

        def get_clean_lines() -> list[str]:
            nonlocal clean_lines_cache
            if clean_lines_cache is None:
                clean_lines_cache = strip_comments_preserve_lines(get_file_content()).splitlines()
            return clean_lines_cache

        # 检查变更块中的静态红线。
        for hunk in f["hunks"]:
            active_lines = [(kind, lno, text) for kind, lno, text in hunk if kind != "-"]
            active_texts = [t for _, _, t in active_lines]

            # 跨行检查无效更新，命中范围须包含至少一条新增行。
            if not is_test and active_lines:
                joined_parts = []
                line_spans: list[tuple[int, int, str, int]] = []
                pos = 0
                for kind, lno, txt in active_lines:
                    seg = txt + "\n"
                    line_spans.append((pos, pos + len(seg), kind, lno))
                    joined_parts.append(seg)
                    pos += len(seg)
                joined = "".join(joined_parts)
                for m in NOOP_UPSERT_RE.finditer(joined):
                    ms, me = m.span()
                    touched_plus = [lno for s, e, k, lno in line_spans if k == "+" and e > ms and s < me]
                    if touched_plus:
                        col = m.group(1) or m.group(2)
                        add(
                            "BLOCKING",
                            "NOOP_DUPLICATE_KEY_UPDATE",
                            fp,
                            touched_plus[0],
                            f"禁止 no-op ON DUPLICATE KEY UPDATE（{col} = {col}）",
                        )

            # 检查整个变更块中的加锁调用，覆盖仅改动跨行参数的情况。
            lock_call_covered_lnos: set[int] = set()
            if not is_test and active_lines:
                for a_idx, (_, call_lno, text) in enumerate(active_lines):
                    stripped_ctx = text.strip()
                    if not stripped_ctx or stripped_ctx.startswith(("//", "*", "#", "--")):
                        continue
                    lock_calls = extract_lock_calls_from_lines(active_texts, a_idx)
                    if not lock_calls:
                        continue
                    clines = get_clean_lines()
                    if 1 <= call_lno <= len(clines) and not LOCK_CALL_START_RE.search(mask_string_literals_same_len(clines[call_lno - 1])):
                        continue
                    for method_name, arg_expr, end_idx in lock_calls:
                        span_end = min(end_idx + 1, len(active_lines))
                        touched_plus_lnos = [
                            active_lines[j][1]
                            for j in range(a_idx, span_end)
                            if active_lines[j][0] == "+"
                        ]
                        if not touched_plus_lnos:
                            continue
                        for j in range(a_idx, span_end):
                            lock_call_covered_lnos.add(active_lines[j][1])
                        verdict, info = check_lock_key_resolution(
                            repo, head, fp, arg_expr, get_file_content(), string_lock_keys, call_lno=call_lno
                        )
                        report_lno = touched_plus_lnos[0]
                        if verdict == "MATCH":
                            add(
                                "BLOCKING",
                                "CROSS_LANG_LOCK_WRONGTYPE",
                                fp,
                                report_lno,
                                f"跨语言 String 锁键（`{info}`）严禁使用 Redisson Hash `{method_name}()`，会触发 WRONGTYPE：`{stripped_ctx[:100]}`",
                            )
                        elif verdict == "UNVERIFIED":
                            add(
                                "WARN",
                                "LOCK_KEY_UNVERIFIED",
                                fp,
                                report_lno,
                                f"新增/变更 Redisson `{method_name}({info[:80]})` 无法静态解析锁键常量，须人工核实是否与跨语言 String 锁冲突",
                            )

            # 逐条检查新增行，并从锁键改动反查调用位置。
            for a_idx, (kind, lno, text) in enumerate(active_lines):
                if kind != "+":
                    continue
                stripped = text.strip()
                if not stripped or stripped.startswith(("//", "*", "#", "--")):
                    continue

                if not is_test:
                    if re.search(r"\bINSERT\s+IGNORE\b", text, re.I):
                        add("BLOCKING", "INSERT_IGNORE_SWALLOW", fp, lno, f"禁止对业务主状态/资金表使用 INSERT IGNORE 静默吞重复：`{stripped[:100]}`")
                    if re.search(r"\.forceUnlock\s*\(", text):
                        add("BLOCKING", "REDIS_FORCE_UNLOCK", fp, lno, f"禁止调用 forceUnlock 删除不确定所有者的锁：`{stripped[:100]}`")

                    if lno not in lock_call_covered_lnos:
                        for sk in string_lock_keys:
                            if sk in text:
                                rev_hit = _check_changed_lock_source_line(
                                    repo, head, fp, lno, get_file_content(), sk, string_lock_keys
                                )
                                if rev_hit:
                                    add(rev_hit[0], rev_hit[1], fp, lno, rev_hit[2])
                                break

                    if re.search(r"\bFOR\s+UPDATE\b", text, re.I):
                        add("WARN", "FOR_UPDATE_ADDED", fp, lno, f"新增 FOR UPDATE 行锁，须确认索引命中与锁序防死锁：`{stripped[:100]}`")

                    if ext == ".java" and re.search(r"\.unlock\s*\(\s*\)", text):
                        nearby = "\n".join(t for _, _, t in active_lines[max(0, a_idx - 5):a_idx + 1])
                        if "isHeldByCurrentThread" not in nearby and "unlockSafely" not in nearby:
                            add("WARN", "UNLOCK_NO_OWNERSHIP_CHECK", fp, lno, f"Java unlock() 前未见 isHeldByCurrentThread() 保护：`{stripped[:100]}`")

                    if ext == ".java" and re.search(r"\bSystem\.out\.print", text):
                        add("WARN", "SYSTEM_OUT_PRINTLN", fp, lno, f"生产 Java 代码新增 System.out 输出：`{stripped[:100]}`")

                    if PII_LOG_CALL_RE.search(text) and PII_FIELD_RE.search(text):
                        if not PII_SAFE_RE.search(text):
                            add("WARN", "POTENTIAL_PII_LOG", fp, lno, f"日志疑似直接输出未脱敏敏感字段，请核对脱敏：`{stripped[:100]}`")

                if is_e2e and re.search(r"\.waitForTimeout\s*\(", text):
                    add("BLOCKING", "PLAYWRIGHT_FIXED_SLEEP", fp, lno, f"E2E 禁止使用固定 sleep waitForTimeout()，请改为可观察状态等待：`{stripped[:100]}`")

    blocking = [x for x in findings if x["severity"] == "BLOCKING"]
    warns = [x for x in findings if x["severity"] == "WARN"]
    return {
        "pass": len(blocking) == 0,
        "repo": str(repo),
        "base": effective_base,
        "head": effective_head,
        "merge_base": merge_base_sha,
        "diff_mode": "two-dot" if two_dot else "three-dot-merge-base",
        "files_changed_count": len(parsed),
        "files_changed": [f["path"] for f in parsed],
        "blocking_count": len(blocking),
        "warn_count": len(warns),
        "findings": findings,
    }


def render_summary(res: dict) -> str:
    if res.get("error"):
        return f"# Diff 门禁执行失败\n- {res['error']}"
    status = "PASS" if res["pass"] else "FAIL"
    mb = f"，merge-base=`{res['merge_base']}`" if res.get("merge_base") else ""
    sep = ".." if res.get("diff_mode") == "two-dot" else "..."
    lines = [
        f"# Diff 范围与静态红线门禁：{status}",
        f"- **仓库**：`{res['repo']}`（`{res['base']}{sep}{res['head']}`{mb}）",
        f"- **变更文件数**：{res['files_changed_count']}（阻断项 `{res['blocking_count']}`，预警项 `{res['warn_count']}`）",
    ]
    if res["findings"]:
        lines.append("\n## 检出明细")
        for f in res["findings"]:
            loc = f"{f['path']}:{f['line']}" if f["line"] else f["path"]
            lines.append(f"- **[{f['severity']} · {f['rule']}]** `{loc}` — {f['detail']}")
    else:
        lines.append("\n- 未检出范围违例或静态红线问题。")
    return "\n".join(lines)


def load_string_lock_keys(path: pathlib.Path) -> tuple[str, ...]:
    """从可选配置读取字符串锁键。文件缺失时使用空清单，文件无效时抛出 ValueError。"""
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return DEFAULT_STRING_LOCK_KEYS
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取门禁配置 {path}，请检查文件权限、UTF-8 编码和 JSON 格式。") from exc
    if not isinstance(config, dict):
        raise ValueError(f"门禁配置 {path} 必须是 JSON 对象。")
    keys = config.get("string_lock_keys", [])
    if not isinstance(keys, list) or any(not isinstance(key, str) or not key.strip() for key in keys):
        raise ValueError(f"门禁配置 {path} 的 string_lock_keys 必须是由非空字符串组成的列表。")
    return tuple(keys)


def main() -> int:
    parser = argparse.ArgumentParser(description="实现后 Git Diff 范围与静态红线门禁")
    parser.add_argument("--repo", required=True, help="目标 Git 仓库路径")
    parser.add_argument("--base", default="origin/master", help="基准引用（默认 origin/master）")
    parser.add_argument("--head", default="HEAD", help="目标引用（默认 HEAD；支持 WORKTREE 或 STAGED）")
    parser.add_argument("--two-dot", action="store_true", help="使用两点法 base..head 替代默认三点法 merge-base 比较")
    parser.add_argument("--whitelist", default="", help="允许改动路径 glob（逗号分隔）")
    parser.add_argument("--blacklist", default="", help="严禁改动路径 glob（逗号分隔，命中即 BLOCKING）")
    parser.add_argument("--strict-whitelist", action="store_true", help="超白名单直接升级为 BLOCKING（默认 WARN）")
    parser.add_argument("--string-lock-key", action="append", default=[], help="补充跨语言字符串锁键前缀（可重复，与配置合并）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")
    args = parser.parse_args()

    repo = pathlib.Path(args.repo).resolve()
    wl = [x.strip() for x in args.whitelist.split(",") if x.strip()]
    bl = [x.strip() for x in args.blacklist.split(",") if x.strip()]
    if any(not key.strip() for key in args.string_lock_key):
        parser.error("--string-lock-key 必须是非空字符串。")
    try:
        configured_keys = load_string_lock_keys(GATE_CONFIG)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    lock_keys = tuple(dict.fromkeys((*configured_keys, *args.string_lock_key)))

    res = scan_diff(
        repo,
        args.base,
        args.head,
        wl,
        bl,
        args.strict_whitelist,
        two_dot=args.two_dot,
        string_lock_keys=lock_keys,
    )
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(render_summary(res))
    return 0 if res.get("pass") else 2


if __name__ == "__main__":
    sys.exit(main())
