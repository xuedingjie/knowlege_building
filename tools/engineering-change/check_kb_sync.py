#!/usr/bin/env python3
"""知识库回挂与防腐确定性门禁脚本（供 change-verification 第 5 步调用）。

检查项（全部只读）：
  1. `docs/30-事实基线与研究/10-事实基线/` 下全部非归档/非逐键事实正文是否已登记至
     `docs/20-项目与系统导航/业务域/` 之一或 `事实基线总表.md`（零孤儿正文）；
  2. `docs/20-项目与系统导航/业务域/*.md` 中各业务域索引的 `## 场景正文` 表格是否保持每篇正文唯一主归属；
  3. 全部业务域索引与 `事实基线总表.md` 是否存在断裂的相对链接；
  4. 单向防腐红线：`docs/30-事实基线与研究/10-事实基线/` 正文不得反向引用 `docs/60-评审与验证记录/changes/` 变更串联单。

返回码：0 = PASS；2 = FAIL。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import urllib.parse

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

WORKSPACE = pathlib.Path(__file__).resolve().parents[2]
DOCS = WORKSPACE / "docs"
IGNORED_FACT_FILENAMES = ("README.md", "事实基线总表.md", "00-业务全链路总览.md")

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#[^)\s]*)?\)")


def strip_code(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", "", text)
    return re.sub(r"`[^`]*`", "", text)


def extract_links(md_path: pathlib.Path) -> list[tuple[str, pathlib.Path]]:
    text = strip_code(md_path.read_text(encoding="utf-8", errors="replace"))
    out = []
    for m in LINK_RE.finditer(text):
        raw = urllib.parse.unquote(m.group(1).strip())
        if not raw or raw.startswith(("http://", "https://", "mailto:", "file://")):
            continue
        out.append((raw, (md_path.parent / raw).resolve()))
    return out


def parse_domain_primary_table(
    md_path: pathlib.Path,
    base_res: pathlib.Path,
) -> tuple[set[str], set[str], list[str]]:
    """提取场景正文表格里的主归属，并返回索引指向的全部事实正文和断链。"""
    text = strip_code(md_path.read_text(encoding="utf-8", errors="replace"))
    in_scene_sec = False
    primary: set[str] = set()
    any_refs: set[str] = set()
    broken: list[str] = []

    for line in text.splitlines():
        if line.startswith("## "):
            in_scene_sec = ("场景正文" in line)
            continue
        for m in LINK_RE.finditer(line):
            raw = urllib.parse.unquote(m.group(1).strip())
            if not raw or raw.startswith(("http://", "https://", "mailto:", "file://")):
                continue
            target = (md_path.parent / raw).resolve()
            if not target.exists():
                broken.append(f"{md_path.name}: {raw}")
                continue
            try:
                rel = target.relative_to(base_res).as_posix()
            except ValueError:
                continue
            any_refs.add(rel)
            if in_scene_sec and line.lstrip().startswith("|"):
                primary.add(rel)
    return primary, any_refs, broken


def is_ignored_fact_file(rel: str) -> bool:
    parts = rel.split("/")
    if any(k in p.lower() for p in parts for k in ("归档", "历史", "archive")):
        return True
    if "逐键/" in rel or re.search(r"^[0-9a-f]{12}\.md$", rel):
        return True
    return parts[-1] in IGNORED_FACT_FILENAMES


def check_kb(docs_root: pathlib.Path | None = None) -> dict:
    """读取指定知识库根目录中的事实正文和业务域索引，返回四类违例。"""
    docs = (docs_root or DOCS).resolve()
    base = docs / "30-事实基线与研究" / "10-事实基线"
    domains_dir = docs / "20-项目与系统导航" / "业务域"
    summary_doc = base / "事实基线总表.md"

    if not base.is_dir() or not domains_dir.is_dir():
        return {
            "pass": False,
            "error": f"知识库目录缺失：{', '.join(str(path) for path in (base, domains_dir) if not path.is_dir())}",
            "checked_fact_docs": 0,
            "orphans": [],
            "duplicate_primary_owners": {},
            "broken_links": [],
            "reverse_manifest_refs": [],
        }

    base_res = base.resolve()
    domain_primary: dict[str, set[str]] = {}
    domain_any: set[str] = set()
    broken_links: list[str] = []

    for d in sorted(domains_dir.glob("*.md")):
        pri, any_r, brk = parse_domain_primary_table(d, base_res)
        domain_primary[d.stem] = pri
        domain_any |= any_r
        broken_links.extend(brk)

    summary_refs: set[str] = set()
    if summary_doc.exists():
        for raw, target in extract_links(summary_doc):
            if not target.exists():
                broken_links.append(f"{summary_doc.name}: {raw}")
            else:
                try:
                    summary_refs.add(target.relative_to(base_res).as_posix())
                except ValueError:
                    pass

    orphans: list[str] = []
    reverse_manifest_refs: list[str] = []
    checked_count = 0

    for md in sorted(base.rglob("*.md")):
        rel = md.relative_to(base).as_posix()
        if is_ignored_fact_file(rel):
            continue
        checked_count += 1
        if rel not in domain_any and rel not in summary_refs:
            orphans.append(rel)
        text = md.read_text(encoding="utf-8", errors="replace")
        if re.search(r"60-评审与验证记录/changes/", text):
            reverse_manifest_refs.append(rel)

    owner_map: dict[str, list[str]] = {}
    for dname, pris in domain_primary.items():
        for rel in pris:
            owner_map.setdefault(rel, []).append(dname)
    duplicate_owners = {rel: sorted(ds) for rel, ds in sorted(owner_map.items()) if len(ds) >= 2}

    ok = not (orphans or duplicate_owners or broken_links or reverse_manifest_refs)
    return {
        "pass": ok,
        "checked_fact_docs": checked_count,
        "orphans": orphans,
        "duplicate_primary_owners": duplicate_owners,
        "broken_links": broken_links,
        "reverse_manifest_refs": reverse_manifest_refs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="知识库回挂、唯一主归属与单向防腐只读门禁")
    parser.add_argument("--docs", "--docs-root", type=pathlib.Path, help="自定义知识库根目录（默认工作区 docs/）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")
    args = parser.parse_args()
    res = check_kb(args.docs)
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["pass"] else "FAIL"
        print(f"# 知识库回挂与防腐门禁：{status}")
        if res.get("error"):
            print(f"- 错误：{res['error']}")
        else:
            print(f"- 已核查非归档事实正文：{res['checked_fact_docs']} 篇")
            print(f"- 孤儿正文：{len(res['orphans'])} | 重复主归属：{len(res['duplicate_primary_owners'])} | 断链：{len(res['broken_links'])} | 反向引用串联单：{len(res['reverse_manifest_refs'])}")
            for label, items in (
                ("孤儿正文", res["orphans"]),
                ("断链", res["broken_links"]),
                ("反向引用串联单", res["reverse_manifest_refs"]),
            ):
                for it in items[:20]:
                    print(f"  - [{label}] {it}")
            for rel, owners in res["duplicate_primary_owners"].items():
                print(f"  - [重复主归属] {rel} -> {', '.join(owners)}")
    return 0 if res["pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
