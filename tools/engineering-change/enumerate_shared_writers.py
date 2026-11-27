#!/usr/bin/env python3
"""跨仓共享资源写入方枚举脚本（严格只读，默认依次尝试 origin/master -> origin/main）。

用途：
  当需求或设计触及共享表（如 account_balance）、跨语言分布式锁或核心枚举时，
  在配置指定的本地仓库中枚举读写入口与锁机制（含 snake_case 表名自动派生 ORM/Accessor 别名、
  多行上下文窗口启发式写判定、常量引用展开与窗口内锁特征检测），并显式报告被跳过仓库与跨语言锁类型风险。

配置：将脚本同目录的 repos.example.json 复制为 repos.json 并填入实际仓库清单。
示例：
  python tools/engineering-change/enumerate_shared_writers.py --resource account_balance
  python tools/engineering-change/enumerate_shared_writers.py --resource account_balance --alias AccountBalanceModel
  python tools/engineering-change/enumerate_shared_writers.py --resource balanceMutationLock --ref HEAD --json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TOOL_DIR = pathlib.Path(__file__).resolve().parent
WORKSPACE = TOOL_DIR.parents[1]
REPOS_CONFIG = TOOL_DIR / "repos.json"
KB_ROOT = WORKSPACE / "docs" / "30-事实基线与研究" / "10-事实基线"

# 多行窗口内写操作启发式正则（SQL / PHP ThinkPHP / Redis 锁）
WRITE_RE = re.compile(
    r"(\b(INSERT\s+INTO|UPDATE\s+[\w`.]+|DELETE\s+FROM|REPLACE\s+INTO)\b"
    r"|->\s*(save|insert|insertGetId|insertAll|update|delete|dec|inc|setDec|setInc|execute)\s*\("
    r"|\b(setIfAbsent|SetNX|SETNX|tryLock|getLock|getFairLock|getReadWriteLock)\s*\("
    r"|->\s*set\s*\([^)]*['\"]NX['\"])",
    re.I,
)
# 大小写敏感的 Java/Go ORM、Accessor 和 DAO 写调用（如 deductAmount、updateById、Freeze、UseBalance）
CAMEL_WRITE_METHOD_RE = re.compile(
    r"\.(save|saveOrUpdate|insert|update|delete|deduct|freeze|unfreeze|upsert|batchInsert|batchUpdate|modify"
    r"|Exec|Create|Insert|Update|Updates|Save|Delete|Deduct|Freeze|Unfreeze|Upsert|Modify|UseBalance|Refund|Settle|Clear|Release)"
    r"(?:[A-Z]\w*)?\s*\("
)
TEST_PATH_RE = re.compile(
    r"((^|/)(test|tests|__tests__|spec)/|_test\.(go|php)$|(Test|Spec)\.(java|kt|ts|js|py)$)",
    re.I,
)
SNAKE_TABLE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")
WORD_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CONST_DEF_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{3,})\s*=\s*['\"]")

LOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("redisson_rlock_hash", re.compile(r"\b(redissonClient|redisson)\.(getLock|getFairLock|getReadWriteLock)\s*\(", re.I)),
    ("redis_string_setnx", re.compile(r"(\b(setIfAbsent|SetNX|SETNX|tryAcquireStringLock)\s*\(|->\s*set\s*\([^)]*['\"]NX['\"])", re.I)),
    ("jvm_semaphore", re.compile(r"\bnew\s+Semaphore\s*\(|\bSemaphore\s+\w+", re.I)),
    ("sql_for_update", re.compile(r"\bFOR\s+UPDATE\b", re.I)),
    ("cas_conditional_update", re.compile(r"\bUPDATE\b[\s\S]{0,400}\bWHERE\b[\s\S]{0,200}\b(version|lease_version|balance|freeze_money|status)\s*(=|>=|>)", re.I)),
]


def load_repos(config_path: pathlib.Path, code_root_override: pathlib.Path | None) -> dict[str, tuple[str, pathlib.Path]]:
    """读取仓库清单，将相对工作区的代码根与仓库子路径解析为 Git 扫描路径。配置无效时抛出 ValueError。"""
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ValueError(f"缺少仓库配置：{config_path}。请参照 repos.example.json 创建配置。") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取仓库配置 {config_path}，请检查文件权限、UTF-8 编码和 JSON 格式。") from exc

    if not isinstance(config, dict):
        raise ValueError(f"仓库配置 {config_path} 必须是 JSON 对象。")
    code_root = config.get("code_root")
    if not isinstance(code_root, str) or not code_root.strip() or pathlib.Path(code_root.strip()).anchor:
        raise ValueError(f"仓库配置 {config_path} 的 code_root 必须是非空的工作区相对路径。")
    entries = config.get("repos")
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"仓库配置 {config_path} 的 repos 必须是非空列表。")

    root = WORKSPACE / (code_root_override if code_root_override is not None else code_root.strip())
    repos: dict[str, tuple[str, pathlib.Path]] = {}
    for index, entry in enumerate(entries):
        label = f"仓库配置 {config_path} 的 repos[{index}]"
        fields = ("alias", "language", "path")
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(field), str) or not entry[field].strip() for field in fields
        ):
            raise ValueError(f"{label} 必须包含非空的 alias、language 和 path 字符串。")
        alias, language, relative_path = (entry[field].strip() for field in fields)
        if pathlib.Path(relative_path).anchor:
            raise ValueError(f"{label} 的 path 必须是相对 code_root 的路径。")
        if alias in repos:
            raise ValueError(f"{label} 的仓库别名重复：{alias}")
        repos[alias] = (language, root / relative_path)
    return repos


def run_git(repo: pathlib.Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout


def resolve_ref(repo: pathlib.Path, requested_ref: str) -> tuple[str | None, str | None]:
    """从本地解析 Git 引用，请求 origin/master 而该引用缺失时尝试 origin/main。"""
    if requested_ref == "WORKTREE":
        rc, out = run_git(repo, "rev-parse", "--short", "HEAD")
        return "WORKTREE", f"WORKTREE({out.strip() if rc == 0 else 'no-head'})"
    candidates = [requested_ref]
    if requested_ref == "origin/master":
        candidates.append("origin/main")
    for ref in candidates:
        rc, out = run_git(repo, "rev-parse", "--short", ref)
        if rc == 0 and out.strip():
            return ref, out.strip()
    return None, None


def derive_aliases(resource: str, extra_aliases: list[str], auto_alias: bool) -> list[str]:
    terms = [resource]
    if auto_alias and SNAKE_TABLE_RE.match(resource):
        pascal = "".join(part.capitalize() for part in resource.split("_"))
        camel = pascal[0].lower() + pascal[1:]
        terms.append(pascal)
        for suffix in ("Model", "Mapper", "DO", "Entity", "Accessor", "Dao", "Repository"):
            terms.append(pascal + suffix)
            terms.append(camel + suffix)
    for a in extra_aliases:
        if a and a not in terms:
            terms.append(a)
    return terms


def grep_repo_term(
    repo: pathlib.Path,
    ref: str,
    term: str,
    exact_substring: bool,
    allow_word_boundary: bool = True,
) -> list[tuple[str, int, str]]:
    use_word = allow_word_boundary and (not exact_substring) and bool(WORD_IDENT_RE.match(term))
    flags = ["grep", "-n", "-I", "-F"]
    if use_word:
        flags.append("-w")
    flags.append(term)
    if ref != "WORKTREE":
        flags.append(ref)
    rc, out = run_git(repo, *flags)
    if rc != 0 or not out.strip():
        return []
    hits = []
    prefix = f"{ref}:"
    for line in out.splitlines():
        raw = line[len(prefix):] if (ref != "WORKTREE" and line.startswith(prefix)) else line
        parts = raw.split(":", 2)
        if len(parts) < 3:
            continue
        fp, lno_s, snippet = parts
        if not lno_s.isdigit():
            continue
        hits.append((fp, int(lno_s), snippet.strip()))
    return hits


def read_repo_file_lines(repo: pathlib.Path, ref: str, file_path: str) -> list[str]:
    if ref == "WORKTREE":
        p = repo / file_path
        if not p.exists():
            return []
        return p.read_text(encoding="utf-8", errors="replace").splitlines()
    rc, content = run_git(repo, "show", f"{ref}:{file_path}")
    if rc != 0:
        return []
    return content.splitlines()


def expand_const_usage_lines(file_lines: list[str], hit_lines: list[int]) -> list[int]:
    """命中行定义字符串常量时，把同文件的引用行加入检测窗口。"""
    const_names: set[str] = set()
    n = len(file_lines)
    for lno in hit_lines:
        if 1 <= lno <= n:
            for m in CONST_DEF_RE.finditer(file_lines[lno - 1]):
                const_names.add(m.group(1))
    if not const_names:
        return hit_lines
    expanded = set(hit_lines)
    pat = re.compile(r"\b(" + "|".join(re.escape(c) for c in const_names) + r")\b")
    for idx, line in enumerate(file_lines, start=1):
        if pat.search(line):
            expanded.add(idx)
    return sorted(expanded)


def extract_windows(file_lines: list[str], hit_lines: list[int], radius: int) -> str:
    if not file_lines:
        return ""
    intervals: list[tuple[int, int]] = []
    n = len(file_lines)
    for lno in sorted(set(hit_lines)):
        s = max(0, lno - 1 - radius)
        e = min(n, lno + radius)
        if intervals and s <= intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], e))
        else:
            intervals.append((s, e))
    chunks = ["\n".join(file_lines[s:e]) for s, e in intervals]
    return "\n---\n".join(chunks)


def detect_locks_in_windows(window_text: str) -> list[str]:
    found = []
    for name, pat in LOCK_PATTERNS:
        if pat.search(window_text):
            found.append(name)
    return found


def find_kb_mentions(resources: list[str]) -> dict[str, list[str]]:
    mentions: dict[str, list[str]] = {r: [] for r in resources}
    if not KB_ROOT.exists():
        return mentions
    for md in KB_ROOT.rglob("*.md"):
        rel = md.relative_to(KB_ROOT).as_posix()
        if any(x in rel for x in ("归档", "历史", "archive/", "逐键/", "原键定位")):
            continue
        text = md.read_text(encoding="utf-8", errors="replace")
        for r in resources:
            if r in text:
                mentions[r].append(rel)
    return mentions


def analyze(
    resources: list[str],
    repos_map: dict[str, tuple[str, pathlib.Path]],
    default_ref: str,
    repo_refs: dict[str, str],
    aliases_extra: list[str],
    auto_alias: bool = True,
    exact_substring: bool = False,
    include_tests: bool = False,
) -> dict:
    per_resource = {}
    all_warnings = []
    kb_mentions = find_kb_mentions(resources)

    resolved_repos: list[tuple[str, str, pathlib.Path, str, str]] = []
    skipped_repos: list[dict[str, str]] = []
    for alias, (lang, repo_path) in repos_map.items():
        if not repo_path.exists():
            skipped_repos.append({"repo": alias, "reason": f"路径不存在: {repo_path}"})
            continue
        req_ref = repo_refs.get(alias, default_ref)
        ref, sha = resolve_ref(repo_path, req_ref)
        if not ref:
            skipped_repos.append({"repo": alias, "reason": f"无法解析引用 `{req_ref}`（含 origin/main 回退）"})
            continue
        resolved_repos.append((alias, lang, repo_path, ref, sha or ""))

    if skipped_repos:
        names = ", ".join(f"{x['repo']}({x['reason']})" for x in skipped_repos)
        all_warnings.append(f"【扫描范围不完整】以下仓库被跳过：{names}")

    for res in resources:
        is_table_resource = bool(SNAKE_TABLE_RE.match(res))
        is_lock_resource = bool(re.search(r"(lock|mutex|mutation)", res, re.I))
        # 仅对 snake_case 表名及其自动派生 ORM 别名启用 -w；锁键前缀（常带尾随 _）默认子串匹配
        allow_word_boundary = is_table_resource and (not is_lock_resource)
        search_terms = derive_aliases(res, aliases_extra if len(resources) == 1 else [], auto_alias)
        repo_entries = []
        locks_by_lang: dict[str, set[str]] = defaultdict(set)
        total_files = 0
        total_write_files = 0

        for alias, lang, repo_path, ref, sha in resolved_repos:
            by_file: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
            for term in search_terms:
                for fp, lno, snip in grep_repo_term(
                    repo_path, ref, term, exact_substring, allow_word_boundary=allow_word_boundary
                ):
                    if not include_tests and TEST_PATH_RE.search(fp):
                        continue
                    by_file[fp].append((lno, snip, term))

            if not by_file:
                continue

            file_items = []
            for fp, raw_lines in sorted(by_file.items()):
                seen_lno: dict[int, tuple[str, str]] = {}
                for lno, snip, term in raw_lines:
                    if lno not in seen_lno:
                        seen_lno[lno] = (snip, term)
                dedup_lines = sorted((lno, snip, term) for lno, (snip, term) in seen_lno.items())
                hit_lnos = [lno for lno, _, _ in dedup_lines]

                file_lines = read_repo_file_lines(repo_path, ref, fp)
                expanded_lnos = expand_const_usage_lines(file_lines, hit_lnos) if is_lock_resource else hit_lnos
                write_window = extract_windows(file_lines, expanded_lnos, radius=8)
                lock_window = extract_windows(file_lines, expanded_lnos, radius=25)

                is_write = bool(WRITE_RE.search(write_window) or CAMEL_WRITE_METHOD_RE.search(write_window))
                locks = detect_locks_in_windows(lock_window)
                if is_write or is_lock_resource:
                    for lk in locks:
                        locks_by_lang[lang].add(lk)

                total_files += 1
                if is_write:
                    total_write_files += 1
                file_items.append({
                    "file": fp,
                    "is_write_candidate": is_write,
                    "locks_detected": locks,
                    "hit_count": len(dedup_lines),
                    "matched_terms": sorted({t for _, _, t in dedup_lines}),
                    "sample_hits": [{"line": lno, "text": snip[:140]} for lno, snip, _ in dedup_lines[:5]],
                })

            file_items.sort(key=lambda x: (not x["is_write_candidate"], -x["hit_count"], x["file"]))
            repo_entries.append({
                "repo": alias,
                "lang": lang,
                "ref": ref,
                "sha": sha,
                "file_count": len(file_items),
                "write_file_count": sum(1 for x in file_items if x["is_write_candidate"]),
                "files": file_items,
            })

        langs_present = sorted({e["lang"] for e in repo_entries})
        langs_with_writes = sorted({e["lang"] for e in repo_entries if e["write_file_count"] > 0})
        all_lock_types = {lk for s in locks_by_lang.values() for lk in s}
        warnings = []
        if len(langs_with_writes) >= 2:
            warnings.append(
                f"【跨语言共享写入】`{res}` 同时被多语言仓库写入（{', '.join(langs_with_writes)}），须按 T3 核对共享契约、锁类型与并发条件更新。"
            )
        if "redisson_rlock_hash" in all_lock_types and "redis_string_setnx" in all_lock_types:
            warnings.append(
                f"【高危红线 WRONGTYPE】`{res}` 相关写入/锁点同时出现 Redisson RLock(Hash) 与 String SETNX 锁，严禁共用同一锁键前缀。"
            )
        if len(langs_present) >= 2 and not all_lock_types:
            warnings.append(
                f"【无锁特征提示】`{res}` 跨语言命中（{', '.join(langs_present)}）但未在命中窗口内检出显式分布式锁或 CAS 条件更新，须人工复核并发保护。"
            )
        all_warnings.extend(warnings)

        per_resource[res] = {
            "search_terms": search_terms,
            "word_boundary_used": allow_word_boundary and (not exact_substring),
            "langs_hit": langs_present,
            "langs_with_writes": langs_with_writes,
            "repos_hit": len(repo_entries),
            "total_files": total_files,
            "total_write_files": total_write_files,
            "locks_by_lang": {k: sorted(v) for k, v in sorted(locks_by_lang.items())},
            "kb_mentions": kb_mentions.get(res, []),
            "warnings": warnings,
            "entries": repo_entries,
        }

    return {
        "default_ref": default_ref,
        "repos_scanned": len(resolved_repos),
        "skipped_repos": skipped_repos,
        "resources": per_resource,
        "warnings": all_warnings,
    }


def render_markdown(res: dict) -> str:
    lines = [
        "# 跨仓共享资源写入方枚举报告",
        f"- **默认基准引用**：`{res['default_ref']}`（优先 `origin/master`，自动回退 `origin/main`）",
        f"- **扫描仓库数**：{res['repos_scanned']}（跳过 `{len(res['skipped_repos'])}`）",
    ]
    if res["skipped_repos"]:
        lines.append("\n## 被跳过仓库（扫描范围缺口）")
        for s in res["skipped_repos"]:
            lines.append(f"- `{s['repo']}`：{s['reason']}")

    if res["warnings"]:
        lines.append("\n## 风险预警")
        for w in res["warnings"]:
            lines.append(f"- {w}")

    for rname, info in res["resources"].items():
        lines.append(f"\n## 资源：`{rname}`")
        lines.append(f"- **检索词（含自动派生）**：{', '.join(f'`{t}`' for t in info['search_terms'])}（词边界 `-w`：`{info['word_boundary_used']}`）")
        lines.append(f"- **命中语言**：{', '.join(info['langs_hit']) or '无'}（疑似写入口语言：{', '.join(info['langs_with_writes']) or '无'}）")
        lines.append(f"- **命中文件**：总计 {info['total_files']} 个，其中疑似写入方 {info['total_write_files']} 个")
        if info["locks_by_lang"]:
            lk_desc = "；".join(f"{lg}: {', '.join(lks)}" for lg, lks in info["locks_by_lang"].items())
            lines.append(f"- **写/锁窗口内检出锁原语**：{lk_desc}")
        else:
            lines.append("- **写/锁窗口内检出锁原语**：未检出")
        if info["kb_mentions"]:
            lines.append(f"- **知识库基线提及**：{', '.join(f'`{m}`' for m in info['kb_mentions'][:8])}")
        else:
            lines.append("- **知识库基线提及**：未在 `docs/30/10` 正文中直接命中")

        for entry in info["entries"]:
            lines.append(
                f"\n### {entry['repo']}（{entry['lang']} · `{entry['ref']}` @ `{entry['sha']}` · 写候选 {entry['write_file_count']}/{entry['file_count']}）"
            )
            for f in entry["files"][:15]:
                tag = "[WRITE]" if f["is_write_candidate"] else "[REF]"
                lks = f" · locks={','.join(f['locks_detected'])}" if f["locks_detected"] else ""
                lines.append(f"- {tag} `{f['file']}`（命中 {f['hit_count']} 行{lks}）")
                for s in f["sample_hits"][:2]:
                    lines.append(f"  - L{s['line']}: `{s['text']}`")
            if len(entry["files"]) > 15:
                lines.append(f"- …… 其余 {len(entry['files']) - 15} 个文件已省略，使用 `--json` 查看全量。")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="跨仓共享资源写入方只读枚举脚本")
    parser.add_argument("--config", type=pathlib.Path, default=REPOS_CONFIG, help="仓库清单（默认脚本同目录的 repos.json）")
    parser.add_argument("--code-root", type=pathlib.Path, help="覆盖代码根目录（接受绝对路径或相对工作区的路径）")
    parser.add_argument("--resource", "-r", action="append", required=True, help="共享表名、锁键或枚举名（可重复指定）")
    parser.add_argument("--alias", "-a", action="append", default=[], help="补充 ORM/Mapper/实体别名（单资源查询时附加）")
    parser.add_argument("--no-auto-alias", action="store_true", help="关闭 snake_case 表名自动派生 ORM/Accessor 别名")
    parser.add_argument("--exact-substring", action="store_true", help="强制关闭词边界 (-w)，改用子串匹配")
    parser.add_argument("--ref", default="origin/master", help="默认 Git 引用（默认 origin/master，自动回退 origin/main；WORKTREE 扫工作树）")
    parser.add_argument("--repo-ref", action="append", default=[], help="单仓覆盖引用，格式 alias=ref（如 order-service=HEAD）")
    parser.add_argument("--repos", default="", help="限定仓库别名（逗号分隔），为空则扫描全部已登记仓库")
    parser.add_argument("--extra-repo", action="append", default=[], help="额外临时仓，格式 alias:Lang:/abs/path")
    parser.add_argument("--include-tests", action="store_true", help="包含测试文件命中")
    parser.add_argument("--strict", action="store_true", help="存在跳过仓库时返回非 0 退出码")
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON")
    args = parser.parse_args()

    try:
        configured_repos = load_repos(args.config, args.code_root)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    extra_repos: dict[str, tuple[str, pathlib.Path]] = {}
    for extra in args.extra_repo:
        parts = extra.split(":", 2)
        if len(parts) != 3 or not all(p.strip() for p in parts):
            print(f"错误：--extra-repo 格式非法（须为 alias:Lang:path）：{extra}", file=sys.stderr)
            return 2
        extra_repos[parts[0].strip()] = (parts[1].strip(), pathlib.Path(parts[2].strip()))

    available_repos = configured_repos | extra_repos
    known_aliases = set(available_repos)
    selected = {x.strip() for x in args.repos.split(",") if x.strip()}
    unknown_repos = sorted(selected - known_aliases)
    if unknown_repos:
        print(
            f"错误：未知的 --repos 仓库别名：{', '.join(unknown_repos)}；可选：{', '.join(sorted(known_aliases))}",
            file=sys.stderr,
        )
        return 2

    repos_map = {alias: repo for alias, repo in available_repos.items() if not selected or alias in selected}

    repo_refs: dict[str, str] = {}
    for item in args.repo_ref:
        if "=" not in item:
            print(f"错误：--repo-ref 格式非法（须为 alias=ref）：{item}", file=sys.stderr)
            return 2
        k, v = item.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k or not v or k not in known_aliases:
            print(f"错误：--repo-ref 包含未知仓库别名或空引用：{item}", file=sys.stderr)
            return 2
        repo_refs[k] = v

    res = analyze(
        args.resource,
        repos_map,
        args.ref,
        repo_refs,
        aliases_extra=args.alias,
        auto_alias=not args.no_auto_alias,
        exact_substring=args.exact_substring,
        include_tests=args.include_tests,
    )
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(res))
    if args.strict and res["skipped_repos"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
