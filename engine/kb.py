#!/usr/bin/env python3
"""
Progressive Exploration, Reverse Blast-Radius, PRD Alignment, Scaffolding & Quality Gate CLI
for ProofKB.

Zero external dependencies: Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import urllib.parse
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# Ensure sibling module import works both as script and as package
_THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

try:
    from .build_proofcore import (
        compute_freshness,
        discover_kb_markdown_files,
        normalize_table_name,
        parse_frontmatter,
        tokenize_for_fts,
    )
    from .config_loader import (
        DEFAULT_E1_RUNTIME_FILE,
        DEFAULT_FE_API_PREFIXES,
        DEFAULT_FORBIDDEN_LINK_PATTERNS,
        DEFAULT_REQUIRE_NONEMPTY_TABLES,
        KBConfig,
        VALID_E1_RESOURCE_TYPES,
        VALID_E1_STATUSES,
        load_config,
        resolve_valid_domains,
    )
except ImportError:
    from build_proofcore import (  # type: ignore[no-redef]
        compute_freshness,
        discover_kb_markdown_files,
        normalize_table_name,
        parse_frontmatter,
        tokenize_for_fts,
    )
    from config_loader import (  # type: ignore[no-redef]
        DEFAULT_E1_RUNTIME_FILE,
        DEFAULT_FE_API_PREFIXES,
        DEFAULT_FORBIDDEN_LINK_PATTERNS,
        DEFAULT_REQUIRE_NONEMPTY_TABLES,
        KBConfig,
        VALID_E1_RESOURCE_TYPES,
        VALID_E1_STATUSES,
        load_config,
        resolve_valid_domains,
    )

# Explicit UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REQUIRED_FM_KEYS: Tuple[str, ...] = (
    "id",
    "layer",
    "kind",
    "title",
    "domains",
    "triggers",
    "tables",
    "locks",
    "repos",
    "keywords",
    "evidence",
    "updated",
)
FM_LIST_KEYS: Set[str] = {"domains", "triggers", "tables", "locks", "repos", "keywords"}
VALID_LAYERS: Set[str] = {"L0", "L1", "L2", "L3"}
VALID_KINDS: Set[str] = {"entry", "glossary", "domain", "chain", "impact", "landmine", "playbook"}

FTS_STOP_ENG_TOKENS: Set[str] = {
    "trg", "prd", "lm", "td", "the", "and", "for", "with",
    "performance", "interface", "config", "common", "base", "service",
    "check", "data", "list", "detail", "info", "code", "name", "user",
    "item", "mode", "field", "value", "result", "error", "update", "create",
    "delete", "query", "handle", "manage", "system", "client", "server",
}

GENERIC_TBL_PART_STOPWORDS: Set[str] = {
    "order", "info", "detail", "record", "interface", "config", "log", "data",
    "list", "task", "flow", "status", "type", "rule", "common", "base",
    "service", "audit", "sync", "check", "result", "handle", "manage",
    "query", "update", "create", "delete", "code", "name", "user", "item",
    "mode", "field", "value", "relation", "mapping", "setting", "history",
    "change", "notice", "event", "center", "system", "platform", "client",
    "server", "method", "error", "report", "count", "total", "limit",
    "index", "batch", "level", "group", "state", "version", "time", "date",
    "month", "year", "daily", "table", "model", "entity", "param", "params",
    "request", "response", "action", "process", "notify", "message",
    "content", "template", "channel", "scene", "source", "target",
}

GENERIC_ROOT_TABLES: Set[str] = {
    "order", "orders", "user", "users", "account", "accounts",
    "sys_config", "config", "settings", "audit_log",
}

# Purely grammatical high-frequency Chinese stop bigrams for bilingual CJK KBs
ZH_STOP_BIGRAMS: Set[str] = {
    "存在", "不存", "需要", "可以", "进行", "是否", "一个", "没有", "不能", "不得",
    "已经", "以及", "通过", "如果", "支持", "新增", "系统", "接口", "数据", "逻辑",
    "问题", "情况", "方式", "功能", "处理", "相关", "对应", "当前", "包括", "同时",
    "必须", "禁止", "自动", "状态", "规则", "流程", "平台", "优化", "重构", "报错",
}


def _escape_like(s: str) -> str:
    """Escape SQLite LIKE wildcards (`%`, `_`, `\\`) for safe literal substring matching."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_ascii_ident_alias(alias: str) -> bool:
    return bool(re.match(r"^[a-zA-Z0-9_./:-]+$", alias))


def _find_alias_matches(alias: str, q_low: str, allow_regex: bool = True) -> List[Tuple[int, int]]:
    al = alias.lower()
    if allow_regex and any(ch in alias for ch in ("(", "?", "{")):
        try:
            return [(m.start(), m.end()) for m in re.finditer(al, q_low)]
        except re.error:
            pass
    if _is_ascii_ident_alias(al):
        if al.isdigit():
            pat = rf"(?<![a-z0-9_.]){re.escape(al)}(?![a-z0-9_.])"
        elif al.startswith("/"):
            pat = rf"{re.escape(al)}(?![a-z0-9_-])"
        else:
            pat = rf"(?<![a-z0-9_]){re.escape(al)}(?![a-z0-9_])"
        return [(m.start(), m.end()) for m in re.finditer(pat, q_low)]
    spans: List[Tuple[int, int]] = []
    start = 0
    while True:
        idx = q_low.find(al, start)
        if idx == -1:
            break
        spans.append((idx, idx + len(al)))
        start = idx + 1
    return spans


def _match_capability_known_gaps(
    query: str,
    hit_triggers: Sequence[str],
    repo_map: Dict[str, Dict[str, Any]],
    capability_known_gaps: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    q_low = query.lower()
    trg_set = set(hit_triggers)
    matched: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    uncloned_repos = [r["repo"] for r in repo_map.values() if r.get("status") == "uncloned_known_gap"]
    uncloned_set_low = {u.lower() for u in uncloned_repos}

    for gap in capability_known_gaps:
        hit_reason = ""
        for al in gap.get("aliases", []):
            if _find_alias_matches(al, q_low):
                hit_reason = al
                break
        if not hit_reason and gap.get("match_on_triggers") and trg_set.intersection(gap.get("triggers", [])):
            hit_reason = sorted(trg_set.intersection(gap.get("triggers", [])))[0]
        if hit_reason and gap["id"] not in seen_ids:
            seen_ids.add(gap["id"])
            item: Dict[str, Any] = {
                "id": gap["id"],
                "title": gap["title"],
                "detail": gap["detail"],
                "matched_on": hit_reason,
                "tables": list(gap.get("tables", [])),
                "entry_hints": list(gap.get("entry_hints", [])),
                "triggers": list(gap.get("triggers", [])),
            }
            gap_aliases_low = {a.lower() for a in gap.get("aliases", [])}
            if uncloned_repos and gap_aliases_low.intersection(uncloned_set_low):
                item["uncloned_repos"] = list(uncloned_repos)
            matched.append(item)

    # Also surface any uncloned_known_gap repo directly mentioned in the query
    for u_repo in uncloned_repos:
        if _find_alias_matches(u_repo, q_low, allow_regex=False):
            uid = f"uncloned:{u_repo}"
            if uid not in seen_ids and not any(u_repo in m.get("uncloned_repos", []) for m in matched):
                seen_ids.add(uid)
                rm = repo_map.get(u_repo, {})
                matched.append(
                    {
                        "id": uid,
                        "title": f"Uncloned repository `{u_repo}` (uncloned_known_gap)",
                        "detail": (
                            f"Repository `{u_repo}` (`{rm.get('rel_path', '')}`) is registered as an uncloned "
                            "known gap; ProofCore static counts for it are 0 and require runtime verification."
                        ),
                        "matched_on": u_repo,
                        "tables": [],
                        "entry_hints": [],
                        "triggers": [],
                        "uncloned_repos": [u_repo],
                    }
                )
    return matched


def _out_dir_skip_dirs(kb_root: pathlib.Path, out_dir: pathlib.Path) -> List[str]:
    try:
        rel = out_dir.resolve().relative_to(kb_root.resolve())
        if rel.parts:
            return [rel.parts[0]]
    except ValueError:
        pass
    return []


def get_db_conn(out_dir: pathlib.Path) -> sqlite3.Connection:
    db_path = out_dir / "index.sqlite"
    if not db_path.exists():
        raise FileNotFoundError(
            f"ProofCore index not found at {db_path}. Run `python build_proofcore.py` first."
        )
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def normalize_lock_prefix(lock_key: str) -> str:
    """Normalize a lock key to detect multi-protocol collisions on the same Redis key prefix."""
    s = lock_key.strip()
    s = re.sub(r"\{var\}|%[a-zA-Z0-9.+_-]+|\$\{[^}]+\}", "", s)
    s = s.strip(" :_-/\"'")
    return s.lower()


def detect_wrongtype_risks(lock_rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Flag any lock key prefix accessed by BOTH Redisson Hash (`redisson_hash`)
    and Redis String (`redis_string_setnx` / `redis_lua`), which causes Redis WRONGTYPE crashes.
    """
    groups: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for row in lock_rows:
        proto = row["lock_protocol"]
        if proto == "db_for_update":
            continue
        norm = normalize_lock_prefix(row["lock_key"])
        if len(norm) < 4:
            continue
        groups[norm].append(row)

    risks: List[Dict[str, Any]] = []
    for norm_key, items in sorted(groups.items()):
        protos = {it["lock_protocol"] for it in items}
        if "redisson_hash" in protos and (
            "redis_string_setnx" in protos or "redis_lua" in protos
        ):
            risks.append(
                {
                    "normalized_key": norm_key,
                    "protocols": sorted(protos),
                    "repos": sorted({it["repo"] for it in items}),
                    "occurrences": [
                        {
                            "repo": it["repo"],
                            "master_sha": (it.get("master_sha") or "")[:9],
                            "file_path": it["file_path"],
                            "line_no": it["line_no"],
                            "lock_key": it["lock_key"],
                            "lock_protocol": it["lock_protocol"],
                        }
                        for it in items[:12]
                    ],
                }
            )
    return risks


def _load_repo_sha_map(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM repos"):
        out[r["repo"]] = dict(r)
    return out


_E1_STATUS_PRIORITY: Dict[str, int] = {
    "RISK_ON": 0,
    "FALSE_NEGATIVE_WARN": 1,
    "UNCLONED_GAP": 2,
    "RUNNING": 3,
    "ACTIVE": 4,
    "STOPPED": 5,
    "DORMANT": 6,
    "NOT_CONFIGURED": 7,
    "NEEDS_E1_CHECK": 8,
}

RE_E1_SENSITIVE = re.compile(
    r"(?:\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
    r"|-----BEGIN\s+[A-Z ]*PRIVATE\s+KEY-----"
    r"|\b(?:AKIA|LTAI)[A-Za-z0-9]{12,}\b"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{12,}"
    r"|(?<![A-Za-z0-9])(?:password|passwd|app[_.]?secret|access[_.]?key[_.]?secret|secret[_.]?key|private[_.]?key)\b\s*[:=]\s*['\"]?[A-Za-z0-9!@#$%^&*._-]{6,}"
    r"|[A-Za-z]:\\+Users\\+|/(?:Users|home)/[a-zA-Z0-9._-]+/)",
    re.IGNORECASE,
)
RE_E1_SENSITIVE_KEY = re.compile(
    r"^(?:password|passwd|app_?secret|access_?key_?secret|private_?key|secret_?key)$",
    re.IGNORECASE,
)


def _e1_doc_has_sensitive(obj: Any) -> bool:
    """Recursively scan decoded JSON keys and string values so JSON escapes (`\\\\`, `\\\"`) never hide secrets or paths."""
    if isinstance(obj, str):
        return bool(RE_E1_SENSITIVE.search(obj))
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                if RE_E1_SENSITIVE.search(k):
                    return True
                if RE_E1_SENSITIVE_KEY.match(k.strip()) and isinstance(v, str) and len(v.strip()) >= 4:
                    return True
                if isinstance(v, str) and RE_E1_SENSITIVE.search(f"{k}={v}"):
                    return True
            if _e1_doc_has_sensitive(v):
                return True
        return False
    if isinstance(obj, list):
        return any(_e1_doc_has_sensitive(item) for item in obj)
    return False


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def _column_exists(conn: sqlite3.Connection, table_name: str, col_name: str) -> bool:
    if not _table_exists(conn, table_name):
        return False
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    return col_name in cols


def _load_e1_runtime(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    if not _table_exists(conn, "e1_runtime"):
        return []
    out: List[Dict[str, Any]] = []
    for r in conn.execute("SELECT * FROM e1_runtime").fetchall():
        d = dict(r)
        d["triggers"] = json.loads(d.pop("triggers_json", "[]") or "[]")
        d["match_aliases"] = json.loads(d.pop("match_aliases_json", "[]") or "[]")
        out.append(d)
    return out


def _annotate_tables_with_e1(
    tables: Sequence[Dict[str, Any]],
    e1_items: Sequence[Dict[str, Any]],
) -> None:
    if not tables or not e1_items:
        return
    tbl_e1: Dict[str, Dict[str, Any]] = {}
    for it in e1_items:
        if it["resource_type"] == "table":
            key = it["name"].strip().lower().split(".")[-1]
            if key not in tbl_e1:
                tbl_e1[key] = it
    for tb in tables:
        bare = str(tb.get("table") or "").strip().lower().split(".")[-1]
        hit = tbl_e1.get(bare)
        if hit:
            tb["e1_id"] = hit["id"]
            tb["e1_status"] = hit["status"]
            tb["e1_evidence"] = hit["evidence"]
            tb["e1_action_hint"] = hit["action_hint"]


def _e1_endpoint_matches(ep_bare_low: str, cand_low: str) -> bool:
    """
    Strict exact or path-segment-anchored match for E1 endpoint/job badges.
    Prevents substring bleed across sibling jobs or similarly prefixed endpoints.
    """
    if not ep_bare_low or not cand_low:
        return False
    if ep_bare_low == cand_low:
        return True
    if "/" in ep_bare_low:
        ep_norm = "/" + ep_bare_low.strip("/")
        if cand_low.startswith("/"):
            c_norm = "/" + cand_low.strip("/")
            return ep_norm == c_norm
        return ep_norm.endswith("/" + cand_low)
    return False


def _annotate_entrypoints_with_e1(
    entrypoints: Sequence[Dict[str, Any]],
    e1_items: Sequence[Dict[str, Any]],
) -> None:
    if not entrypoints or not e1_items:
        return
    ep_e1 = [it for it in e1_items if it["resource_type"] in ("job", "endpoint")]
    if not ep_e1:
        return
    for ep in entrypoints:
        raw_name = str(ep.get("name") or "").strip()
        bare_name = raw_name.split(" ", 1)[1].strip() if " " in raw_name and raw_name.split(" ", 1)[0].isupper() else raw_name
        name_low = bare_name.lower()
        ep_repo = str(ep.get("repo") or "").strip()
        best: Optional[Tuple[int, Dict[str, Any]]] = None
        for it in ep_e1:
            if it["repo"] and ep_repo and it["repo"] != ep_repo:
                continue
            it_name_low = it["name"].strip().lower()
            score = 0
            if _e1_endpoint_matches(name_low, it_name_low):
                score = 10
            else:
                for al in it.get("match_aliases") or []:
                    al_low = al.strip().lower()
                    if _e1_endpoint_matches(name_low, al_low):
                        score = max(score, 8)
            if score > 0 and (best is None or score > best[0]):
                best = (score, it)
        if best is not None:
            hit = best[1]
            ep["e1_id"] = hit["id"]
            ep["e1_status"] = hit["status"]
            ep["e1_evidence"] = hit["evidence"]


def _query_e1_runtime(
    e1_items: Sequence[Dict[str, Any]],
    *,
    triggers: Optional[Sequence[str]] = None,
    tables: Optional[Sequence[str]] = None,
    repos: Optional[Sequence[str]] = None,
    endpoints: Optional[Sequence[str]] = None,
    query_tokens: Optional[Set[str]] = None,
    limit: int = 12,
) -> List[Dict[str, Any]]:
    if not e1_items:
        return []
    trg_set = {t.strip().upper() for t in (triggers or []) if t and t.strip()}
    tbl_set = {t.strip().lower().split(".")[-1] for t in (tables or []) if t and t.strip()}
    repo_set = {r.strip() for r in (repos or []) if r and r.strip()}
    ep_terms = [e.strip().lower() for e in (endpoints or []) if e and len(e.strip()) >= 3]
    q_toks = {t.lower() for t in (query_tokens or set()) if len(t) >= 2}

    scored: List[Tuple[int, int, str, Dict[str, Any]]] = []
    for it in e1_items:
        sc = 0
        nm_low = it["name"].lower()
        aliases_low = [a.lower() for a in (it.get("match_aliases") or [])]
        blob = " ".join([nm_low, *aliases_low, it.get("evidence", "").lower(), it.get("action_hint", "").lower()])

        if tbl_set:
            if it["resource_type"] == "table" and nm_low.split(".")[-1] in tbl_set:
                sc += 25
            elif any(tb in aliases_low or (len(tb) >= 5 and tb in blob) for tb in tbl_set):
                sc += 12
        for ep in ep_terms:
            ep_bare = ep.split(" ", 1)[1].strip() if " " in ep and ep.split(" ", 1)[0].isalpha() else ep
            if it["resource_type"] in ("job", "endpoint", "service") and (
                _e1_endpoint_matches(ep_bare, nm_low)
                or _e1_endpoint_matches(nm_low, ep_bare)
                or any(
                    _e1_endpoint_matches(ep_bare, a) or _e1_endpoint_matches(a, ep_bare)
                    for a in aliases_low
                )
            ):
                sc += 22
        if repo_set and it["repo"] in repo_set:
            sc += 10
        it_trgs = set(it.get("triggers") or [])
        trg_hits = trg_set.intersection(it_trgs)
        if trg_hits:
            sc += 5 * len(trg_hits)
        if q_toks:
            blob_toks = set(tokenize_for_fts(blob).split())
            matched = q_toks.intersection(blob_toks)
            for tok in matched:
                sc += 6 if (tok.isascii() and ("_" in tok or len(tok) >= 6)) else 1
            for tok in q_toks:
                if len(tok) >= 4 and (tok in nm_low or any(tok in a for a in aliases_low)):
                    sc += 8
        if sc > 0:
            prio = _E1_STATUS_PRIORITY.get(it["status"], 9)
            scored.append((-sc, prio, it["id"], it))

    scored.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in scored[:limit]]


def _query_comment_signals(
    conn: sqlite3.Connection,
    *,
    repos: Optional[Sequence[str]] = None,
    terms: Optional[Sequence[str]] = None,
    kinds: Optional[Sequence[str]] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    if not _table_exists(conn, "comment_signals"):
        return []
    repo_list = [r.strip() for r in (repos or []) if r and r.strip()]
    term_list: List[str] = []
    for t in (terms or []):
        tl = str(t or "").strip().lower()
        if len(tl) >= 4 and tl not in ("order", "status", "type", "code", "info", "config", "service", "impl"):
            if tl not in term_list:
                term_list.append(tl)

    if not repo_list and not term_list:
        return []

    where_clauses: List[str] = []
    params: List[Any] = []
    if kinds:
        placeholders = ",".join("?" for _ in kinds)
        where_clauses.append(f"signal_kind IN ({placeholders})")
        params.extend(kinds)
    if repo_list:
        placeholders = ",".join("?" for _ in repo_list[:10])
        where_clauses.append(f"repo IN ({placeholders})")
        params.extend(repo_list[:10])
    if term_list:
        t_sub: List[str] = []
        for tl in term_list[:10]:
            esc = _escape_like(tl)
            t_sub.append(
                "(lower(snippet) LIKE ? ESCAPE '\\' OR lower(symbol_hint) LIKE ? ESCAPE '\\' OR lower(file_path) LIKE ? ESCAPE '\\')"
            )
            params.extend([f"%{esc}%", f"%{esc}%", f"%{esc}%"])
        where_clauses.append("(" + " OR ".join(t_sub) + ")")

    sql = (
        "SELECT repo, file_path, line_no, signal_kind, symbol_hint, snippet FROM comment_signals "
        + ("WHERE " + " AND ".join(where_clauses) if where_clauses else "")
        + " ORDER BY CASE signal_kind WHEN 'warning_comment' THEN 1 WHEN 'commented_guard' THEN 2 ELSE 3 END, repo, file_path, line_no "
        + f"LIMIT {max(1, int(limit) * 2)}"
    )
    rows = conn.execute(sql, params).fetchall()
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, int]] = set()
    for r in rows:
        key = (r["repo"], r["file_path"], int(r["line_no"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(r))
        if len(out) >= limit:
            break
    return out


def _build_comment_signal_terms(
    tables: Sequence[str],
    q_tokens: Sequence[str],
    ep_hints: Sequence[str],
    l2_data: Dict[str, Any],
) -> List[str]:
    """Build balanced, deduplicated search terms for `comment_signals` (tables + touched file stems + ASCII tokens)."""
    generic_stems = {
        "index", "main", "app", "util", "utils", "handler", "service",
        "controller", "model", "models", "common", "base", "helper", "types",
    }

    def _stem(fp: str) -> str:
        base = fp.replace("\\", "/").rsplit("/", 1)[-1]
        if "." in base:
            base = base.rsplit(".", 1)[0]
        return base.strip()

    uniq_tables: List[str] = []
    for t in tables:
        tl = str(t or "").strip()
        if tl and tl not in uniq_tables:
            uniq_tables.append(tl)

    file_stems: List[str] = []
    seen_stems: Set[str] = set()

    def _add_stem(fp: str) -> None:
        st = _stem(fp)
        stl = st.lower()
        if len(st) >= 5 and stl not in generic_stems and stl not in seen_stems:
            seen_stems.add(stl)
            file_stems.append(st)

    for tb in (l2_data.get("proofcore_tables") or []):
        for bucket in ("writers", "orm_only"):
            for w in tb.get(bucket, []):
                for smp in (w.get("samples") or []):
                    _add_stem(str(smp).split(":", 1)[0])
    for lk in (l2_data.get("proofcore_locks") or []):
        if lk.get("file_path"):
            _add_stem(str(lk["file_path"]))
    for ep in (l2_data.get("proofcore_entrypoints") or []):
        if ep.get("file_path"):
            _add_stem(str(ep["file_path"]))

    ascii_hints: List[str] = []
    for tok in list(q_tokens) + list(ep_hints):
        s = str(tok or "").strip()
        if s.isascii() and len(s) >= 5 and s not in ascii_hints:
            ascii_hints.append(s)

    out: List[str] = []
    seen: Set[str] = set()

    def _push(items: Sequence[str], cap: int) -> None:
        added = 0
        for it in items:
            il = it.lower()
            if il not in seen:
                seen.add(il)
                out.append(it)
                added += 1
                if added >= cap or len(out) >= 10:
                    return

    _push(uniq_tables, 4)
    _push(file_stems, 4)
    _push(ascii_hints, 2)
    _push(uniq_tables, 10)
    _push(file_stems, 10)
    _push(ascii_hints, 10)
    return out[:10]


def _infer_triggers_from_query(
    query: str,
    trigger_catalog: Dict[str, Dict[str, Any]],
) -> List[str]:
    if not trigger_catalog:
        return []
    q_low = query.lower()
    scores: Dict[str, int] = collections.Counter()

    explicit_trgs: Set[str] = set()
    for m in re.finditer(r"\bTRG-\d{2}\b", query, re.IGNORECASE):
        trg = m.group(0).upper()
        if trg in trigger_catalog:
            scores[trg] += 12
            explicit_trgs.add(trg)

    primary_matched_tables: Set[str] = set()
    for info in trigger_catalog.values():
        tlist = info.get("tables", [])
        if tlist and _find_alias_matches(tlist[0], q_low):
            primary_matched_tables.add(tlist[0].lower())

    for trg, info in trigger_catalog.items():
        claimed_spans: List[Tuple[int, int]] = []
        primary_tbl_score = 0
        pending_sec_tbl_score = 0
        alias_score = 0
        tbl_set_low = {t.lower() for t in info.get("tables", [])}

        for t_idx, tbl in enumerate(info.get("tables", [])):
            spans = _find_alias_matches(tbl, q_low)
            if spans:
                fresh = [
                    sp for sp in spans
                    if not any(c0 <= sp[0] and sp[1] <= c1 for c0, c1 in claimed_spans)
                ]
                if fresh:
                    claimed_spans.extend(fresh)
                    if t_idx == 0:
                        primary_tbl_score += 6
                    elif tbl.lower() in primary_matched_tables:
                        pending_sec_tbl_score += 3
                    else:
                        primary_tbl_score += 3

        sorted_aliases = sorted(info.get("aliases", []), key=lambda a: len(a), reverse=True)
        for alias in sorted_aliases:
            spans = _find_alias_matches(alias, q_low)
            if not spans:
                continue
            fresh = [
                sp for sp in spans
                if not any(c0 <= sp[0] and sp[1] <= c1 for c0, c1 in claimed_spans)
            ]
            if fresh:
                claimed_spans.extend(fresh)
                eff_len = len(re.sub(r"\([^)]*\)", "", alias))
                pts = 3 if eff_len >= 3 else 2
                if alias.lower() in primary_matched_tables and alias.lower() in tbl_set_low:
                    pending_sec_tbl_score += pts
                else:
                    alias_score += pts

        total_add = primary_tbl_score + alias_score
        if pending_sec_tbl_score and (alias_score > 0 or primary_tbl_score > 0 or trg in explicit_trgs):
            total_add += pending_sec_tbl_score
        if total_add > 0:
            scores[trg] += total_add

    if not scores:
        return []
    ranked = scores.most_common(7)
    top_score = ranked[0][1]
    min_score = max(2, int(top_score * 0.25)) if len(ranked) > 5 else 2
    return [t for t, sc in ranked if sc >= min_score][:7]


def _safe_md_snippet(text: str, max_len: int = 200) -> str:
    """
    Cleanly normalize and truncate a Markdown snippet without emitting double bullets,
    raw table-row fragments, unclosed backticks/bold markers, broken links, or sliced HTML.
    """
    if not text:
        return ""
    s = text.strip()
    s = re.sub(r"<br\s*/?>", "; ", s, flags=re.IGNORECASE)
    s = re.sub(r"</?[a-zA-Z][^>]*>", "", s)

    if s.startswith("|"):
        cells = [c.strip() for c in s.strip("|").split("|")]
        cells = [c for c in cells if c and not re.match(r"^:?-+:?$", c)]
        if cells:
            if len(cells) >= 2:
                s = f"{cells[0]}: {cells[1]}" + (f" ({'; '.join(cells[2:])})" if len(cells) > 2 else "")
            else:
                s = cells[0]

    s = re.sub(r"^(?:[#>\-*•]+\s+)+", "", s).strip()
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\s+-\s+\*\*", "; **", s)
    s = re.sub(r"\s+", " ", s).strip()

    if len(s) > max_len:
        cut = s[: max_len - 1]
        if cut.count("`") % 2 == 1:
            last_bt = cut.rfind("`")
            if last_bt > max_len // 3:
                cut = cut[:last_bt]
        if cut.count("**") % 2 == 1:
            last_b = cut.rfind("**")
            if last_b > max_len // 3:
                cut = cut[:last_b]
        cut = re.sub(r"[\s,，、;；:：(\[（`*_\\/<]+$", "", cut)
        s = cut + "…"

    if s.count("`") % 2 == 1:
        s = s.replace("`", "")
    if s.count("**") % 2 == 1:
        s = s.replace("**", "")
    return s.strip()


def _meaningful_query_tokens(
    query: str,
    trigger_catalog: Dict[str, Dict[str, Any]],
) -> List[str]:
    if trigger_catalog:
        sanitized = re.sub(
            r"\b(TRG-\d{2})\b",
            lambda m: m.group(0) if m.group(1).upper() in trigger_catalog else " ",
            query,
            flags=re.IGNORECASE,
        )
    else:
        sanitized = query
    tok_str = tokenize_for_fts(sanitized)
    all_toks = [t for t in dict.fromkeys(tok_str.split()) if len(t) >= 2]
    return [
        t for t in all_toks
        if t not in ZH_STOP_BIGRAMS and t not in FTS_STOP_ENG_TOKENS
    ]


def _fts_search_cards(
    conn: sqlite3.Connection,
    query: str,
    trigger_catalog: Dict[str, Dict[str, Any]],
    limit: int = 40,
) -> Dict[str, float]:
    raw_tokens = _meaningful_query_tokens(query, trigger_catalog)
    if not raw_tokens:
        if trigger_catalog and re.fullmatch(r"\s*TRG-\d{2}\s*", query, re.IGNORECASE) and query.strip().upper() not in trigger_catalog:
            return {}
        tok_str = tokenize_for_fts(query)
        raw_tokens = [
            t for t in dict.fromkeys(tok_str.split())
            if t and t not in ZH_STOP_BIGRAMS and t not in FTS_STOP_ENG_TOKENS
        ]
    if not raw_tokens:
        return {}

    eng_first = [t for t in raw_tokens if re.match(r"^[a-z0-9_./:-]+$", t)]
    cjk_rest = [t for t in raw_tokens if t not in eng_first]
    ordered_tokens = (eng_first + cjk_rest)[:96]

    fts_expr = " OR ".join('"' + t.replace('"', "") + '"' for t in ordered_tokens)
    scores: Dict[str, float] = {}
    try:
        rows = conn.execute(
            """
            SELECT card_id, bm25(kb_cards_fts, 0.0, 10.0, 8.0, 5.0, 6.0, 7.0, 7.0, 1.0) AS rank
            FROM kb_cards_fts
            WHERE kb_cards_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (fts_expr, limit),
        ).fetchall()
        for r in rows:
            scores[r["card_id"]] = abs(float(r["rank"])) + 1.0
    except sqlite3.OperationalError:
        pass
    return scores


def _rank_cards_for_query(
    conn: sqlite3.Connection,
    query: str,
    inferred_triggers: List[str],
    trigger_catalog: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    fts_scores = _fts_search_cards(conn, query, trigger_catalog, limit=80)
    q_low = query.lower()
    q_tokens = set(_meaningful_query_tokens(query, trigger_catalog))
    trg_set = set(inferred_triggers)

    ranked: List[Tuple[float, Dict[str, Any]]] = []
    for row in conn.execute("SELECT * FROM kb_cards"):
        c = dict(row)
        c["domains"] = json.loads(c["domains_json"] or "[]")
        c["triggers"] = json.loads(c["triggers_json"] or "[]")
        c["tables"] = json.loads(c["tables_json"] or "[]")
        c["locks"] = json.loads(c["locks_json"] or "[]")
        c["repos"] = json.loads(c["repos_json"] or "[]")
        c["keywords"] = json.loads(c["keywords_json"] or "[]")

        fts_sc = fts_scores.get(c["id"], 0.0)
        score = fts_sc
        direct_meta_hits = 0
        hit_trgs = trg_set.intersection(c["triggers"])
        if hit_trgs and c["kind"] != "entry":
            direct_meta_hits += len(hit_trgs)
            n_trgs = len(c["triggers"])
            if n_trgs <= 6:
                score += 8.0 * len(hit_trgs)
            elif n_trgs <= 8:
                score += 5.5 * len(hit_trgs)
            else:
                score += 1.5 * len(hit_trgs)
        for kw in c["keywords"]:
            kw_low = kw.lower()
            if len(kw_low) >= 2 and _find_alias_matches(kw, q_low, allow_regex=False):
                score += 6.0
                direct_meta_hits += 1
        for tbl in c["tables"]:
            tbl_low = tbl.lower()
            if _find_alias_matches(tbl_low, q_low, allow_regex=False):
                score += 8.0
                direct_meta_hits += 1
            else:
                tbl_parts = {p for p in tbl_low.split("_") if len(p) >= 4 and p not in GENERIC_TBL_PART_STOPWORDS}
                if tbl_parts.intersection(q_tokens):
                    score += 4.5
                    direct_meta_hits += 1
        for lk in c["locks"]:
            norm_lk = normalize_lock_prefix(lk)
            if norm_lk and len(norm_lk) >= 4 and norm_lk in q_low:
                score += 8.0
                direct_meta_hits += 1
        title_toks = set(tokenize_for_fts(c["title"]).split())
        overlap = len(q_tokens.intersection(title_toks))
        if overlap:
            score += 3.5 * overlap
            direct_meta_hits += overlap

        if not trg_set and direct_meta_hits == 0:
            body_toks = set(tokenize_for_fts(c["body"]).split())
            distinct_body_hits = len(q_tokens.intersection(body_toks))
            if len(q_tokens) >= 2:
                if distinct_body_hits < 2 or score < 6.0:
                    continue
            else:
                if distinct_body_hits < 1 or score < 1.5:
                    continue

        if score > 0:
            c["score"] = round(score, 2)
            c["fts_score"] = round(fts_sc, 2)
            c["direct_meta_hits"] = direct_meta_hits
            ranked.append((score, c))

    ranked.sort(key=lambda item: (-item[0], item[1]["path"]))
    return [c for _, c in ranked]


def _query_proofcore_for_tables(
    conn: sqlite3.Connection,
    tables: Sequence[str],
    repo_map: Dict[str, Dict[str, Any]],
    max_tables: int = 8,
    repo_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for tbl in list(dict.fromkeys(t.lower() for t in tables if t))[:max_tables]:
        if repo_filter:
            rows = conn.execute(
                """
                SELECT repo, file_path, line_no, access_mode, snippet
                FROM table_refs
                WHERE table_name = ? AND repo = ?
                ORDER BY CASE access_mode
                    WHEN 'WRITE_UPDATE' THEN 1
                    WHEN 'WRITE_INSERT' THEN 2
                    WHEN 'WRITE_DELETE' THEN 3
                    WHEN 'WRITE_ORM' THEN 4
                    WHEN 'ORM_ENTITY' THEN 5
                    ELSE 6 END, repo, file_path, line_no
                """,
                (tbl, repo_filter),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT repo, file_path, line_no, access_mode, snippet
                FROM table_refs
                WHERE table_name = ?
                ORDER BY CASE access_mode
                    WHEN 'WRITE_UPDATE' THEN 1
                    WHEN 'WRITE_INSERT' THEN 2
                    WHEN 'WRITE_DELETE' THEN 3
                    WHEN 'WRITE_ORM' THEN 4
                    WHEN 'ORM_ENTITY' THEN 5
                    ELSE 6 END, repo, file_path, line_no
                """,
                (tbl,),
            ).fetchall()
        if not rows:
            continue
        by_repo: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            rn = r["repo"]
            if rn not in by_repo:
                rm = repo_map.get(rn, {})
                msha = rm.get("master_sha") or rm.get("default_sha") or ""
                by_repo[rn] = {
                    "repo": rn,
                    "master_sha": msha if msha == "working_tree" else msha[:9],
                    "lang": rm.get("lang", ""),
                    "diverged": bool(rm.get("diverged") and int(rm.get("ahead_of_master") or 0) > 0),
                    "modes": collections.Counter(),
                    "samples": [],
                }
            by_repo[rn]["modes"][r["access_mode"]] += 1
            if len(by_repo[rn]["samples"]) < 3:
                by_repo[rn]["samples"].append(
                    f"{r['file_path']}:{r['line_no']} [{r['access_mode']}]"
                )
        writers = []
        orm_only = []
        readers = []
        for entry in by_repo.values():
            modes_dict = dict(entry["modes"])
            entry["modes"] = modes_dict
            if any(m.startswith("WRITE_") for m in modes_dict):
                writers.append(entry)
            elif "ORM_ENTITY" in modes_dict:
                orm_only.append(entry)
            else:
                readers.append(entry)
        writers.sort(key=lambda x: (-sum(v for k, v in x["modes"].items() if k.startswith("WRITE_")), x["repo"]))
        orm_only.sort(key=lambda x: (-x["modes"].get("ORM_ENTITY", 0), x["repo"]))
        readers.sort(key=lambda x: (-sum(x["modes"].values()), x["repo"]))
        results.append(
            {
                "table": tbl,
                "total_refs": len(rows),
                "writers": writers,
                "orm_only": orm_only,
                "readers": readers,
            }
        )
    return results


def _dedup_display_locks(lock_rows: Sequence[Dict[str, Any]], limit: int = 40) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    order: List[Tuple[str, str, str]] = []
    for row in lock_rows:
        gkey = (normalize_lock_prefix(row["lock_key"]) or row["lock_key"].lower(), row["lock_protocol"], row["repo"])
        if gkey not in grouped:
            d = dict(row)
            d["occurrences"] = 1
            grouped[gkey] = d
            order.append(gkey)
        else:
            grouped[gkey]["occurrences"] += 1
    proto_prio = {"redisson_hash": 0, "redis_string_setnx": 1, "redis_lua": 2, "db_for_update": 3}
    items = [grouped[k] for k in order]
    items.sort(key=lambda x: (proto_prio.get(x["lock_protocol"], 9), -x["occurrences"], x["lock_key"], x["repo"]))
    return items[:limit]


def _query_proofcore_locks(
    conn: sqlite3.Connection,
    lock_hints: Sequence[str],
    tables: Sequence[str],
    repos: Sequence[str],
    repo_map: Dict[str, Dict[str, Any]],
    trigger_catalog: Dict[str, Dict[str, Any]],
    fuzzy_generic_tables: bool = False,
    active_triggers: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    matched: List[Dict[str, Any]] = []
    seen_ids: Set[int] = set()

    def add_rows(rows: Sequence[sqlite3.Row]) -> None:
        for r in rows:
            if r["id"] in seen_ids:
                continue
            seen_ids.add(r["id"])
            d = dict(r)
            rm = repo_map.get(d["repo"], {})
            d["master_sha"] = rm.get("master_sha", "")
            d["lang"] = rm.get("lang", "")
            matched.append(d)

    all_hints: List[str] = list(lock_hints)
    if active_triggers is not None:
        for t in active_triggers:
            for lk in trigger_catalog.get(t, {}).get("locks", []):
                all_hints.append(lk)
    else:
        specific_tbls = {t.lower() for t in tables if t and t.lower() not in GENERIC_ROOT_TABLES}
        for info in trigger_catalog.values():
            tlist = [t.lower() for t in info.get("tables", []) if t.lower() not in GENERIC_ROOT_TABLES]
            if tlist and specific_tbls.intersection(tlist[:2]):
                for lk in info.get("locks", []):
                    all_hints.append(lk)

    for lk in dict.fromkeys(all_hints):
        norm = normalize_lock_prefix(lk)
        if len(norm) < 3:
            continue
        esc = _escape_like(norm)
        esc_nound = _escape_like(norm.replace("_", ""))
        add_rows(
            conn.execute(
                """
                SELECT * FROM locks
                WHERE lower(lock_key) LIKE ? ESCAPE '\\'
                   OR replace(lower(lock_key), '_', '') LIKE ? ESCAPE '\\'
                ORDER BY CASE lock_protocol
                    WHEN 'redisson_hash' THEN 1
                    WHEN 'redis_string_setnx' THEN 2
                    WHEN 'redis_lua' THEN 3
                    ELSE 4 END, lock_key, repo, line_no
                LIMIT 100
                """,
                (f"%{esc}%", f"%{esc_nound}%"),
            ).fetchall()
        )

    for tbl in list(dict.fromkeys(tables))[:8]:
        t_low = tbl.lower()
        t_bare = t_low.split(".")[-1]
        if t_bare in GENERIC_ROOT_TABLES and not fuzzy_generic_tables:
            add_rows(
                conn.execute(
                    "SELECT * FROM locks WHERE lower(lock_key) = ? ORDER BY repo, line_no LIMIT 40",
                    (f"sql:{t_low}",),
                ).fetchall()
            )
            continue
        esc_t = _escape_like(t_bare)
        esc_nound = _escape_like(t_bare.replace("_", ""))
        add_rows(
            conn.execute(
                """
                SELECT * FROM locks
                WHERE lower(lock_key) = ?
                   OR lower(lock_key) LIKE ? ESCAPE '\\'
                   OR replace(lower(lock_key), '_', '') LIKE ? ESCAPE '\\'
                ORDER BY CASE lock_protocol
                    WHEN 'redisson_hash' THEN 1
                    WHEN 'redis_string_setnx' THEN 2
                    WHEN 'redis_lua' THEN 3
                    ELSE 4 END, repo, line_no
                LIMIT 120
                """,
                (f"sql:{t_low}", f"%{esc_t}%", f"%{esc_nound}%"),
            ).fetchall()
        )

    if not matched and repos:
        for rn in list(dict.fromkeys(repos))[:5]:
            add_rows(
                conn.execute(
                    """
                    SELECT * FROM locks WHERE repo = ?
                    ORDER BY CASE lock_protocol
                        WHEN 'redisson_hash' THEN 1
                        WHEN 'redis_string_setnx' THEN 2
                        WHEN 'redis_lua' THEN 3
                        ELSE 4 END, lock_key LIMIT 40
                    """,
                    (rn,),
                ).fetchall()
            )

    expanded_for_wt = list(matched)
    checked_prefixes: Set[str] = set()
    for row in matched:
        if row["lock_protocol"] == "db_for_update":
            continue
        pref = normalize_lock_prefix(row["lock_key"])
        if len(pref) >= 5 and pref not in checked_prefixes:
            checked_prefixes.add(pref)
            esc_p = _escape_like(pref)
            for r in conn.execute(
                "SELECT * FROM locks WHERE lock_protocol != 'db_for_update' AND lower(lock_key) LIKE ? ESCAPE '\\' LIMIT 80",
                (f"%{esc_p}%",),
            ).fetchall():
                if r["id"] not in seen_ids:
                    d = dict(r)
                    rm = repo_map.get(d["repo"], {})
                    d["master_sha"] = rm.get("master_sha", "")
                    d["lang"] = rm.get("lang", "")
                    expanded_for_wt.append(d)

    wrongtype_risks = detect_wrongtype_risks(expanded_for_wt)
    return {
        "locks": _dedup_display_locks(matched, limit=40),
        "wrongtype_risks": wrongtype_risks,
    }


def _query_proofcore_enums(
    conn: sqlite3.Connection,
    terms: Sequence[str],
    repo_filter: Optional[str] = None,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    clean_terms: List[str] = []
    for t in terms:
        tl = t.strip().lower()
        if len(tl) < 3 or tl in ("order", "status", "type", "code", "info", "all", "api", "the"):
            continue
        if tl not in clean_terms:
            clean_terms.append(tl)
    if not clean_terms:
        return []

    def _code_sort_key(val: str) -> Tuple[int, int, str]:
        s = (val or "").strip()
        if re.fullmatch(r"-?\d+", s):
            return (0, int(s), s)
        return (1, 0, s.lower())

    has_doc_col = _column_exists(conn, "enums_constants", "doc_comment")
    doc_sel = "doc_comment" if has_doc_col else "'' AS doc_comment"

    candidates_by_id: Dict[int, Tuple[int, int, str, str, Tuple[int, int, str], Dict[str, Any]]] = {}
    for term_idx, term in enumerate(clean_terms[:12]):
        esc = _escape_like(term)
        term_nound = term.replace("_", "")
        esc_nound = _escape_like(term_nound)
        doc_where = " OR lower(doc_comment) LIKE ? ESCAPE '\\'" if has_doc_col else ""
        sql = f"""
            SELECT id, repo, group_name, code_val, symbol, file_path, line_no, snippet, {doc_sel}
            FROM enums_constants
            WHERE (lower(group_name) LIKE ? ESCAPE '\\'
                   OR replace(lower(group_name), '_', '') LIKE ? ESCAPE '\\'
                   OR lower(symbol) LIKE ? ESCAPE '\\'
                   OR replace(lower(symbol), '_', '') LIKE ? ESCAPE '\\'{doc_where})
        """
        params: List[Any] = [f"%{esc}%", f"%{esc_nound}%", f"%{esc}%", f"%{esc_nound}%"]
        if has_doc_col:
            params.append(f"%{esc}%")
        if repo_filter:
            sql += " AND repo = ?"
            params.append(repo_filter)
        sql += " LIMIT 400"
        exact_norms = {term_nound, term_nound + "enum", term_nound + "enums", term_nound + "const", term_nound + "constants"}
        for r in conn.execute(sql, params).fetchall():
            d = dict(r)
            gn_nound = (d["group_name"] or "").replace("_", "").lower()
            if gn_nound in exact_norms:
                tier = 0
            elif gn_nound.startswith(term_nound):
                tier = 1
            elif term_nound in gn_nound or term in (d["group_name"] or "").lower():
                tier = 2
            else:
                tier = 3
            rk = (tier, term_idx, d["group_name"].lower(), d["repo"], _code_sort_key(d["code_val"]), d)
            prev = candidates_by_id.get(d["id"])
            if prev is None or rk[:4] < prev[:4]:
                candidates_by_id[d["id"]] = rk

    if not candidates_by_id:
        return []

    ranked = sorted(candidates_by_id.values(), key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
    distinct_groups = {(x[5]["repo"], x[5]["group_name"]) for x in ranked}
    max_per_group = 6 if len(distinct_groups) > 1 else limit

    out: List[Dict[str, Any]] = []
    chosen_ids: Set[int] = set()
    per_group: Dict[Tuple[str, str], int] = collections.Counter()
    for item in ranked:
        d = item[5]
        gk = (d["repo"], d["group_name"])
        if per_group[gk] >= max_per_group:
            continue
        out.append(d)
        chosen_ids.add(d["id"])
        per_group[gk] += 1
        if len(out) >= limit:
            return out
    for item in ranked:
        d = item[5]
        if d["id"] in chosen_ids:
            continue
        out.append(d)
        chosen_ids.add(d["id"])
        if len(out) >= limit:
            break
    return out


def _query_proofcore_call_edges(
    conn: sqlite3.Connection,
    repos: Sequence[str],
    endpoint: Optional[str] = None,
    limit: int = 25,
) -> Dict[str, List[Dict[str, Any]]]:
    has_tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_edges'"
    ).fetchone()
    if not has_tbl:
        return {"upstream_callers": [], "downstream_callees": []}

    upstream: List[Dict[str, Any]] = []
    downstream: List[Dict[str, Any]] = []

    if endpoint:
        ep_clean = endpoint.split("?", 1)[0].strip().lower()
        if ep_clean:
            esc = _escape_like(ep_clean)
            rows = conn.execute(
                """
                SELECT caller_repo, target_repo, edge_kind, target_symbol, file_path, line_no
                FROM call_edges
                WHERE lower(target_symbol) LIKE ? ESCAPE '\\'
                ORDER BY edge_kind, caller_repo, target_repo
                LIMIT ?
                """,
                (f"%{esc}%", limit),
            ).fetchall()
            for r in rows:
                upstream.append(dict(r))
            return {"upstream_callers": upstream, "downstream_callees": downstream}

    repo_list = list(dict.fromkeys(r for r in repos if r))[:8]
    if not repo_list:
        return {"upstream_callers": [], "downstream_callees": []}

    placeholders = ",".join("?" * len(repo_list))
    up_rows = conn.execute(
        f"""
        WITH ranked AS (
            SELECT caller_repo, target_repo, edge_kind, target_symbol,
                   file_path || ':' || line_no AS sample_loc,
                   COUNT(*) OVER (PARTITION BY caller_repo, target_repo, edge_kind) AS edge_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY caller_repo, target_repo, edge_kind
                       ORDER BY target_symbol, file_path, line_no
                   ) AS rn
            FROM call_edges
            WHERE target_repo IN ({placeholders})
        )
        SELECT caller_repo, target_repo, edge_kind, edge_count,
               target_symbol AS sample_symbol, sample_loc
        FROM ranked
        WHERE rn = 1
        ORDER BY edge_count DESC, caller_repo
        LIMIT ?
        """,
        (*repo_list, limit),
    ).fetchall()
    down_rows = conn.execute(
        f"""
        WITH ranked AS (
            SELECT caller_repo, target_repo, edge_kind, target_symbol,
                   file_path || ':' || line_no AS sample_loc,
                   COUNT(*) OVER (PARTITION BY caller_repo, target_repo, edge_kind) AS edge_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY caller_repo, target_repo, edge_kind
                       ORDER BY target_symbol, file_path, line_no
                   ) AS rn
            FROM call_edges
            WHERE caller_repo IN ({placeholders})
        )
        SELECT caller_repo, target_repo, edge_kind, edge_count,
               target_symbol AS sample_symbol, sample_loc
        FROM ranked
        WHERE rn = 1
        ORDER BY edge_count DESC, target_repo
        LIMIT ?
        """,
        (*repo_list, limit),
    ).fetchall()
    return {
        "upstream_callers": [dict(r) for r in up_rows],
        "downstream_callees": [dict(r) for r in down_rows],
    }


def _mine_entrypoint_hints(
    query: str,
    hit_triggers: Sequence[str],
    top_cards: Sequence[Dict[str, Any]],
    trigger_catalog: Dict[str, Dict[str, Any]],
) -> List[str]:
    hints: List[str] = []
    for tok in re.findall(r"[a-zA-Z0-9_/-]{3,}", query):
        if tok.lower() not in ("the", "and", "for", "order", "all", "api", "http"):
            hints.append(tok)
    per_trg_hints = [list(trigger_catalog.get(t, {}).get("entry_hints", [])) for t in hit_triggers]
    if per_trg_hints:
        max_len = max(len(h) for h in per_trg_hints)
        for i in range(max_len):
            for hlist in per_trg_hints:
                if i < len(hlist):
                    hints.append(hlist[i])
    re_id_hint = re.compile(
        r"(?:/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_{}-]+){1,4}|"
        r"\b[A-Z][a-zA-Z0-9]{2,}(?:Job|Handler|Controller|Task|Callback|Listener|Sync|Worker|Service|Consumer|Router)\b)"
    )
    for c in top_cards[:4]:
        for kw in c.get("keywords", []):
            if re.match(r"^[a-zA-Z0-9_./-]{3,}$", kw) and kw.lower() not in ("order", "all", "api", "true", "false"):
                hints.append(kw)
        for m in re_id_hint.finditer(c.get("body") or ""):
            hints.append(m.group(0))

    seen: Set[str] = set()
    clean: List[str] = []
    stop = {"order", "all", "api", "the", "and", "for", "true", "false", "status", "type", "info"}
    for h in hints:
        hl = h.strip().lower()
        if len(hl) < 3 or hl in stop or hl in seen:
            continue
        seen.add(hl)
        clean.append(h.strip())
    return clean[:28]


def _query_proofcore_entrypoints(
    conn: sqlite3.Connection,
    keywords: Sequence[str],
    repos: Sequence[str],
    repo_map: Dict[str, Dict[str, Any]],
    limit: int = 25,
) -> List[Dict[str, Any]]:
    scored: Dict[int, Tuple[float, Dict[str, Any]]] = {}
    repo_set = set(repos)

    eng_terms = [
        k.lower()
        for k in keywords
        if re.match(r"^[a-zA-Z0-9_./-]{3,}$", k)
        and k.lower() not in ("the", "and", "for", "order", "all", "api", "info", "status", "type")
    ]
    for rank_idx, term in enumerate(list(dict.fromkeys(eng_terms))[:24]):
        is_path_hint = "/" in term
        esc_term = _escape_like(term)
        rows = conn.execute(
            """
            SELECT * FROM entrypoints
            WHERE lower(name) LIKE ? ESCAPE '\\' OR lower(file_path) LIKE ? ESCAPE '\\'
            ORDER BY CASE kind
                WHEN 'fe_api_call' THEN 1
                WHEN 'xxl_job' THEN 2
                WHEN 'scheduled' THEN 3
                WHEN 'kafka_listener' THEN 4
                WHEN 'rocketmq_listener' THEN 5
                WHEN 'rabbitmq_listener' THEN 6
                WHEN 'py_task' THEN 7
                WHEN 'py_script' THEN 8
                WHEN 'go_cron' THEN 9
                WHEN 'feign_client' THEN 10
                ELSE 11 END, repo, file_path
            LIMIT 14
            """,
            (f"%{esc_term}%", f"%{esc_term}%"),
        ).fetchall()
        for r in rows:
            eid = r["id"]
            name_low = (r["name"] or "").lower()
            if r["kind"] == "fe_api_call" and re.search(
                r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js|html?|vue)$", name_low
            ):
                continue
            sc = max(1.0, 12.0 - rank_idx * 0.5)
            if term in name_low:
                sc += 6.0
            if is_path_hint and term in name_low:
                sc += 10.0
            if r["kind"] in (
                "xxl_job", "scheduled", "kafka_listener", "rocketmq_listener",
                "rabbitmq_listener", "fe_api_call", "py_task", "py_script",
            ):
                sc += 3.0
            if repo_set and r["repo"] in repo_set:
                sc += 4.0
            if eid in scored:
                prev_sc, prev_d = scored[eid]
                scored[eid] = (prev_sc + sc * 0.6, prev_d)
            else:
                d = dict(r)
                msha = repo_map.get(d["repo"], {}).get("master_sha") or ""
                d["master_sha"] = msha if msha == "working_tree" else msha[:9]
                scored[eid] = (sc, d)

    ranked = sorted(scored.values(), key=lambda x: (-x[0], x[1]["kind"], x[1]["repo"], x[1]["name"]))
    out: List[Dict[str, Any]] = []
    per_repo: Dict[str, int] = collections.Counter()
    seen_name_repo: Set[Tuple[str, str]] = set()
    for _sc, d in ranked:
        nr = (d["repo"], d["name"])
        if nr in seen_name_repo:
            continue
        if per_repo[d["repo"]] >= 2:
            continue
        seen_name_repo.add(nr)
        per_repo[d["repo"]] += 1
        out.append(d)
        if len(out) >= limit:
            break
    return out


def _extract_tagged_sections(
    body: str,
    prefix_regex: str,
    hit_triggers: Set[str],
    query_tokens: Set[str],
    max_items: int = 6,
) -> List[Dict[str, str]]:
    if not body:
        return []
    pat = re.compile(
        rf"(?m)^(?:#+\s*|[-*]\s*\*\*|\|\s*(?:\*\*|`)?)({prefix_regex})(?:`|\*\*)?\b(.*)$"
    )
    matches = list(pat.finditer(body))
    if not matches:
        return []

    re_trg_range = re.compile(r"`?TRG-(\d{2})`?\s*(?:\.\.|~|～|—)\s*`?TRG-(\d{2})`?")
    by_code: Dict[str, Tuple[int, int, Dict[str, str]]] = {}

    for idx, m in enumerate(matches):
        code = m.group(1).strip()
        start = m.start()
        line_end = body.find("\n", start)
        first_line = body[start : (line_end if line_end != -1 else len(body))].strip()
        is_table = first_line.startswith("|")

        if is_table:
            chunk = first_line
            cells = [c.strip() for c in first_line.strip("|").split("|")]
            if len(cells) >= 3:
                heading = _safe_md_snippet(cells[1], 80)
                rule_txt = _safe_md_snippet(cells[2], 180)
                docs_txt = _safe_md_snippet(cells[3], 90) if len(cells) >= 4 else ""
                summary = f"{rule_txt} (ref: {docs_txt})" if docs_txt else rule_txt
            else:
                heading = _safe_md_snippet(first_line, 120)
                summary = ""
        else:
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            chunk = body[start:end].strip()
            chunk_lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()][:5]
            raw_heading = re.sub(r"^[#*\-\|\s`]+", "", chunk_lines[0]).strip(" *|`")
            raw_heading = re.sub(rf"^{re.escape(code)}\s*[·:\-|：]*\s*", "", raw_heading).strip()
            heading = _safe_md_snippet(raw_heading, 120)
            body_joined = "; ".join(_safe_md_snippet(ln, 140) for ln in chunk_lines[1:4])
            summary = _safe_md_snippet(body_joined, 240)

        range_trgs: Set[str] = set()
        for rm in re_trg_range.finditer(chunk):
            lo, hi = int(rm.group(1)), int(rm.group(2))
            if 1 <= lo <= hi <= 99:
                for n in range(lo, hi + 1):
                    range_trgs.add(f"TRG-{n:02d}")
        chunk_explicit = re_trg_range.sub(" ", chunk)

        score = 0
        if code in hit_triggers:
            score += 20
        for trg in hit_triggers:
            if trg in chunk_explicit:
                score += 10
        if range_trgs and hit_triggers.intersection(range_trgs):
            score += 2
        if is_table:
            head_toks = query_tokens.intersection(set(tokenize_for_fts(chunk).split()))
            body_toks: Set[str] = set()
        else:
            all_lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
            head_cond = "\n".join(all_lines[:2])
            body_lines = [
                ln
                for ln in all_lines[2:]
                if not ln.startswith(
                    ("- **Check", "- **Verify", "- **Ref", "- **See", "- **必查", "- **核对", "- **参考", "- **关联")
                )
            ]
            head_toks = query_tokens.intersection(set(tokenize_for_fts(head_cond).split()))
            body_toks = (
                query_tokens.intersection(set(tokenize_for_fts("\n".join(body_lines)).split()))
                - head_toks
            )
        score += len(head_toks) * 4 + len(body_toks) * 1

        if score > 0:
            is_detail = 0 if is_table else 1
            cand = (is_detail, score, {"code": code, "heading": heading, "summary": summary})
            prev = by_code.get(code)
            if prev is None or (cand[0], cand[1]) > (prev[0], prev[1]):
                by_code[code] = cand

    items = sorted(by_code.values(), key=lambda x: (-x[1], x[2]["code"]))
    return [it[2] for it in items[:max_items]]


def _select_diverse_landmines(
    scored_items: List[Tuple[float, Set[str], Dict[str, str]]],
    limit: int,
    max_per_source: int = 3,
) -> List[Dict[str, str]]:
    if not scored_items:
        return []
    distinct_sources = {e["source"] for _, _, e in scored_items}
    if len(distinct_sources) <= 1:
        return [e for _, _, e in scored_items[:limit]]

    top_sc = scored_items[0][0]
    min_div_sc = top_sc * 0.55
    min_trg_cov_sc = top_sc * 0.35
    chosen: List[Dict[str, str]] = []
    chosen_ids: Set[str] = set()
    per_src: Dict[str, int] = collections.Counter()
    covered_trgs: Set[str] = set()

    for sc, item_trgs, entry in scored_items:
        src = entry["source"]
        if per_src[src] >= max_per_source:
            continue
        is_uncovered_trg = bool(item_trgs - covered_trgs) and per_src[src] == 0
        if sc < min_div_sc and not (is_uncovered_trg and sc >= min_trg_cov_sc):
            continue
        chosen.append(entry)
        chosen_ids.add(f"{src}:{entry['id']}")
        per_src[src] += 1
        covered_trgs.update(item_trgs)
        if len(chosen) >= limit:
            return chosen
    for _sc, _trgs, entry in scored_items:
        k = f"{entry['source']}:{entry['id']}"
        if k in chosen_ids:
            continue
        chosen.append(entry)
        chosen_ids.add(k)
        if len(chosen) >= limit:
            break
    return chosen


def _extract_landmines_from_cards(
    landmine_cards: Sequence[Dict[str, Any]],
    query_tokens: Set[str],
    hit_triggers: Set[str],
) -> Dict[str, List[Dict[str, str]]]:
    live_bugs: List[Tuple[float, Set[str], Dict[str, str]]] = []
    latent_traps: List[Tuple[float, Set[str], Dict[str, str]]] = []
    seen: Set[str] = set()

    re_lm = re.compile(r"(LM-[A-Z0-9]+-\d+).*?(LIVE-BUG|LATENT-TRAP)", re.IGNORECASE)
    re_tag = re.compile(r"\b(LIVE-BUG|LATENT-TRAP)\b", re.IGNORECASE)

    for card in landmine_cards:
        parent_score = float(card.get("score") or 0.0)
        card_trgs = set(card.get("triggers") or [])
        shared_trgs = len(hit_triggers.intersection(card_trgs))
        body_text = card.get("body") or ""
        has_structured_lm = bool(re_lm.search(body_text))
        lines = body_text.splitlines()
        for idx, line in enumerate(lines):
            m = re_lm.search(line)
            if m:
                lm_id = m.group(1).upper()
                sev = m.group(2).upper()
                key = f"{card['path']}:{lm_id}"
                if key in seen:
                    continue
                seen.add(key)
                ctx_lines = [l.strip() for l in lines[idx : min(len(lines), idx + 5)] if l.strip()]
                text_block = " ".join(ctx_lines)
                toks = set(tokenize_for_fts(text_block).split())
                q_hits = len(query_tokens.intersection(toks))
                p0_bonus = 10.0 if "P0" in ctx_lines[0] else 0.0
                matched_inline_trgs = {t for t in hit_triggers if t in text_block}
                direct_trg_bonus = len(matched_inline_trgs) * 14.0
                rel_score = (
                    parent_score * 1.1
                    + shared_trgs * 4.0
                    + q_hits * 9.0
                    + p0_bonus
                    + direct_trg_bonus
                )
                entry = {
                    "id": lm_id,
                    "severity": sev,
                    "source": card["path"],
                    "summary": _safe_md_snippet(ctx_lines[0], 150),
                    "detail": _safe_md_snippet("; ".join(ctx_lines[1:3]), 200) if len(ctx_lines) > 1 else "",
                }
                if sev == "LIVE-BUG":
                    live_bugs.append((rel_score, matched_inline_trgs, entry))
                else:
                    latent_traps.append((rel_score, matched_inline_trgs, entry))
            elif (
                not has_structured_lm
                and re_tag.search(line)
                and not re.match(r"^##\s+(?:[0-9]+\.|[一二三四五]、)", line.strip())
                and (line.startswith(("#", "|", "-")) or "**" in line)
            ):
                sev_m = re_tag.search(line)
                if not sev_m:
                    continue
                sev = sev_m.group(1).upper()
                clean = _safe_md_snippet(line, 150)
                if len(clean) < 12 or clean in seen:
                    continue
                seen.add(clean)
                entry = {
                    "id": card["id"],
                    "severity": sev,
                    "source": card["path"],
                    "summary": clean,
                    "detail": "",
                }
                if sev == "LIVE-BUG":
                    live_bugs.append((parent_score, set(), entry))
                else:
                    latent_traps.append((parent_score, set(), entry))

    live_bugs.sort(key=lambda x: (-x[0], x[2]["id"]))
    latent_traps.sort(key=lambda x: (-x[0], x[2]["id"]))
    return {
        "live_bugs": _select_diverse_landmines(live_bugs, limit=10, max_per_source=3),
        "latent_traps": _select_diverse_landmines(latent_traps, limit=12, max_per_source=3),
    }


def _extract_glossary_snippets(
    glossary_cards: Sequence[Dict[str, Any]],
    query_tokens: Set[str],
    max_lines: int = 8,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for card in glossary_cards[:4]:
        scored_lines: List[Tuple[int, str]] = []
        for ln in (card.get("body") or "").splitlines():
            s = ln.strip()
            if not s or s.startswith(("#", "---", "|---")):
                continue
            if s.startswith(("|", "-", "*")):
                toks = set(tokenize_for_fts(s).split())
                ov = len(query_tokens.intersection(toks))
                if ov > 0:
                    cleaned = _safe_md_snippet(s, 180)
                    if cleaned and len(cleaned) >= 10:
                        scored_lines.append((ov, cleaned))
        scored_lines.sort(key=lambda x: -x[0])
        if not scored_lines:
            continue
        out.append(
            {
                "id": card["id"],
                "path": card["path"],
                "title": card["title"],
                "highlights": [x[1] for x in scored_lines[:3]],
            }
        )
        if len(out) >= max_lines:
            break
    return out


def _collect_e1_preflight(
    conn: sqlite3.Connection,
    hit_triggers: Set[str],
    query_tokens: Set[str],
    trigger_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[str]:
    """
    Dynamically extract matching runtime preflight bullets/rows from `04-impact/e1-runtime-card.md`
    using configured triggers, their tables/locks, and query tokens (320-char cap, up to 10 items).
    """
    if not hit_triggers and not query_tokens:
        return []
    row = conn.execute(
        "SELECT body FROM kb_cards WHERE path LIKE '%e1-runtime-card.md' LIMIT 1"
    ).fetchone()
    if not row:
        return []

    trg_cat = trigger_catalog or {}
    trg_tables: Set[str] = set()
    trg_locks: Set[str] = set()
    for t in hit_triggers:
        info = trg_cat.get(t, {})
        for tb in info.get("tables", []):
            if tb and tb.lower() not in GENERIC_ROOT_TABLES:
                trg_tables.add(tb.lower())
        for lk in info.get("locks", []):
            nlk = normalize_lock_prefix(lk)
            if len(nlk) >= 4:
                trg_locks.add(nlk)

    scored: List[Tuple[int, str]] = []
    seen_snippets: Set[str] = set()
    for ln in (row["body"] or "").splitlines():
        s = ln.strip()
        if not s or s.startswith(("#", "|---", "```")):
            continue
        if s.startswith(("|", "-", "*")):
            s_low = s.lower()
            toks = set(tokenize_for_fts(s).split())
            matched_toks = query_tokens.intersection(toks)
            sc = sum(
                6 if (tok.isascii() and ("_" in tok or len(tok) >= 8)) else 1
                for tok in matched_toks
            )
            for t in hit_triggers:
                if t in s:
                    sc += 6
            for tb in trg_tables:
                if tb in s_low:
                    sc += 4
            for lk in trg_locks:
                if lk in s_low:
                    sc += 4
            if sc > 0:
                cleaned = _safe_md_snippet(s, 320)
                if cleaned and cleaned not in seen_snippets:
                    seen_snippets.add(cleaned)
                    scored.append((sc, cleaned))

    scored.sort(key=lambda x: -x[0])
    if not scored:
        if not hit_triggers:
            return []
        fallback: List[str] = []
        for ln in (row["body"] or "").splitlines():
            if ln.strip().startswith(("-", "*")) and len(ln.strip()) > 15:
                cleaned = _safe_md_snippet(ln, 320)
                if cleaned and cleaned not in fallback:
                    fallback.append(cleaned)
            if len(fallback) >= 6:
                break
        return fallback
    return [x[1] for x in scored[:10]]


def run_explore(
    kb_root: Optional[pathlib.Path] = None,
    query: str = "",
    depth: str = "all",
    config: Optional[KBConfig] = None,
    config_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    cfg = config or load_config(config_path=config_path, kb_root=kb_root)
    trigger_catalog = cfg.triggers
    conn = get_db_conn(cfg.out_dir)
    try:
        repo_map = _load_repo_sha_map(conn)
        inferred_triggers = _infer_triggers_from_query(query, trigger_catalog)
        cap_gaps = _match_capability_known_gaps(
            query, inferred_triggers, repo_map, cfg.capability_known_gaps
        )
        if not inferred_triggers and cap_gaps:
            for g in cap_gaps:
                for t in g.get("triggers", []):
                    if t not in inferred_triggers:
                        inferred_triggers.append(t)

        ranked_cards = _rank_cards_for_query(conn, query, inferred_triggers, trigger_catalog)
        q_tokens = set(_meaningful_query_tokens(query, trigger_catalog))

        if inferred_triggers:
            hit_triggers = list(inferred_triggers)[:7]
        else:
            expanded: List[str] = []
            for c in ranked_cards[:2]:
                if (
                    c["kind"] in ("domain", "chain", "landmine")
                    and int(c.get("direct_meta_hits") or 0) >= 1
                    and c["score"] >= 10.0
                    and len(c["triggers"]) <= 4
                ):
                    for t in c["triggers"]:
                        if t not in expanded:
                            expanded.append(t)
            hit_triggers = expanded[:4]
            if hit_triggers:
                ranked_cards = _rank_cards_for_query(conn, query, hit_triggers, trigger_catalog)
                cap_gaps = _match_capability_known_gaps(
                    query, hit_triggers, repo_map, cfg.capability_known_gaps
                )
        hit_trg_set = set(hit_triggers)

        if not hit_triggers and not ranked_cards and not cap_gaps:
            return {
                "query": query,
                "depth": depth,
                "matched": False,
                "L1": {"triggers": [], "glossary": [], "domains": []},
                "L2": {} if depth == "l1" else {
                    "chains": [], "impact_hubs": [], "proofcore_tables": [],
                    "proofcore_locks": [], "wrongtype_risks": [], "proofcore_entrypoints": [],
                    "proofcore_call_edges": {"upstream_callers": [], "downstream_callees": []},
                    "proofcore_enums": [],
                },
                "L3": {} if depth in ("l1", "l2") else {
                    "landmine_cards": [], "live_bugs": [], "latent_traps": [],
                    "prd_blindspot_probes": [], "tech_design_mustcovers": [], "redlines": [],
                    "e1_preflight": [], "known_gaps": [], "diverged_workspace_repos": [],
                },
            }

        top_ranked_score = float(ranked_cards[0]["score"]) if ranked_cards else 0.0

        def _matches_domain(card: Dict[str, Any]) -> bool:
            if not hit_trg_set:
                return True
            if hit_trg_set.intersection(card.get("triggers") or []):
                return True
            return int(card.get("direct_meta_hits") or 0) >= 1 or float(card.get("fts_score") or 0.0) >= 10.0

        def _matches_chain_or_lm(card: Dict[str, Any]) -> bool:
            if not hit_trg_set:
                return True
            if hit_trg_set.intersection(card.get("triggers") or []):
                return True
            return (
                int(card.get("direct_meta_hits") or 0) >= 2
                and float(card.get("score") or 0.0) >= top_ranked_score * 0.45
            )

        glossary_cards = [c for c in ranked_cards if c["kind"] == "glossary"][:4]
        domain_cards = [c for c in ranked_cards if c["kind"] == "domain" and _matches_domain(c)][:5]
        chain_cards = [
            c for c in ranked_cards
            if c["kind"] == "chain" and not c["path"].endswith("README.md") and _matches_chain_or_lm(c)
        ][:5]
        impact_cards = [c for c in ranked_cards if c["kind"] == "impact"][:5]
        landmine_cards = [
            c for c in ranked_cards
            if c["kind"] == "landmine" and not c["path"].endswith("README.md") and _matches_chain_or_lm(c)
        ][:5]
        if hit_triggers:
            covered_lm_trgs: Set[str] = set()
            for lc in landmine_cards:
                covered_lm_trgs.update(lc.get("triggers") or [])
            lm_ids = {lc["id"] for lc in landmine_cards}
            for trg in hit_triggers[:4]:
                if trg in covered_lm_trgs:
                    continue
                for cand in ranked_cards:
                    if (
                        cand["kind"] == "landmine"
                        and not cand["path"].endswith("README.md")
                        and cand["id"] not in lm_ids
                        and trg in (cand.get("triggers") or [])
                    ):
                        landmine_cards.append(cand)
                        lm_ids.add(cand["id"])
                        covered_lm_trgs.update(cand.get("triggers") or [])
                        break
                if len(landmine_cards) >= 6:
                    break
        if not landmine_cards and ranked_cards:
            landmine_cards = [
                c for c in ranked_cards
                if c["kind"] == "landmine" and not c["path"].endswith("README.md")
            ][:3]

        q_low = query.lower()
        tables: List[str] = []
        lock_tables: List[str] = []
        locks: List[str] = []
        repos: List[str] = []

        lock_owner_trgs: Dict[str, Set[str]] = collections.defaultdict(set)
        table_owner_trgs: Dict[str, Set[str]] = collections.defaultdict(set)
        for t_id, t_info in trigger_catalog.items():
            for lk in t_info.get("locks", []):
                nlk = normalize_lock_prefix(lk)
                if nlk:
                    lock_owner_trgs[nlk].add(t_id)
            for tb_i in t_info.get("tables", [])[:2]:
                tb_l = tb_i.lower()
                if tb_l not in GENERIC_ROOT_TABLES:
                    table_owner_trgs[tb_l].add(t_id)

        known_db_tables = {
            r[0] for r in conn.execute("SELECT DISTINCT table_name FROM table_refs").fetchall()
        }
        core_tables_set = {t.lower() for t in cfg.core_tables}
        for tok in re.findall(r"[a-zA-Z_][a-zA-Z0-9_.]{2,}", q_low):
            nt = normalize_table_name(None, tok, cfg.preserve_schema_prefixes)
            if nt and (nt in known_db_tables or nt in core_tables_set or "_" in nt or "." in nt):
                tables.append(nt)
                lock_tables.append(nt)

        for g in cap_gaps:
            tables.extend(g.get("tables", []))
            lock_tables.extend(g.get("tables", []))

        per_trg_tables = [list(trigger_catalog.get(t, {}).get("tables", [])) for t in hit_triggers]
        if per_trg_tables:
            max_tlen = max(len(tl) for tl in per_trg_tables)
            for i in range(max_tlen):
                for tl in per_trg_tables:
                    if i < len(tl):
                        tables.append(tl[i])
        for t in hit_triggers:
            locks.extend(trigger_catalog.get(t, {}).get("locks", []))
            for tb_i in trigger_catalog.get(t, {}).get("tables", [])[:2]:
                lock_tables.append(tb_i)

        seed_cards = [
            c for c in (chain_cards[:3] + landmine_cards[:3])
            if not hit_trg_set
            or (
                hit_trg_set.intersection(c.get("triggers") or [])
                and float(c.get("score") or 0.0) >= top_ranked_score * 0.45
            )
        ]
        if not seed_cards:
            seed_cards = chain_cards[:2] + landmine_cards[:2]
        for c in seed_cards:
            tables.extend(c["tables"][:5])
            for tb_c in c["tables"][:5]:
                tb_cl = tb_c.lower()
                owners = table_owner_trgs.get(tb_cl)
                if not hit_trg_set or not owners or hit_trg_set.intersection(owners) or tb_cl in q_low:
                    lock_tables.append(tb_c)
            for lk_c in c["locks"][:4]:
                nlk = normalize_lock_prefix(lk_c)
                owners = lock_owner_trgs.get(nlk)
                if not hit_trg_set or not owners or hit_trg_set.intersection(owners) or (nlk and nlk in q_low):
                    locks.append(lk_c)
            for r_entry in c["repos"]:
                repos.append(r_entry.split("@")[0].strip())

        l1_data = {
            "triggers": [
                {"id": t, "title": trigger_catalog.get(t, {}).get("title", t)}
                for t in hit_triggers
            ],
            "glossary": _extract_glossary_snippets(glossary_cards, q_tokens),
            "domains": [
                {"id": c["id"], "path": c["path"], "title": c["title"], "score": c["score"]}
                for c in domain_cards
            ],
        }

        e1_all = _load_e1_runtime(conn)
        ep_hints: List[str] = []
        l2_data: Dict[str, Any] = {}
        if depth in ("l2", "l3", "all"):
            pc_tables = _query_proofcore_for_tables(conn, tables, repo_map, max_tables=8)
            _annotate_tables_with_e1(pc_tables, e1_all)
            pc_locks = _query_proofcore_locks(
                conn, locks, lock_tables, repos, repo_map,
                trigger_catalog=trigger_catalog,
                active_triggers=hit_triggers if hit_triggers else None,
            )
            ep_hints = _mine_entrypoint_hints(
                query, hit_triggers, chain_cards[:3] + landmine_cards[:2], trigger_catalog
            )
            for g in cap_gaps:
                for eh in g.get("entry_hints", []):
                    if eh not in ep_hints:
                        ep_hints.insert(0, eh)
            pc_eps = _query_proofcore_entrypoints(conn, ep_hints, repos, repo_map, limit=18)
            _annotate_entrypoints_with_e1(pc_eps, e1_all)
            # Augment `repos` with ProofCore-discovered writers/locks/entrypoints so `call_edges`
            # and `diverged_workspace_repos` still surface when KB cards have `repos: []`.
            discovered_repos: List[str] = list(dict.fromkeys(repos))
            seen_r = set(discovered_repos)
            for tb in pc_tables:
                for bucket in ("writers", "orm_only"):
                    for w in tb.get(bucket, []):
                        rn = (w.get("repo") or "").strip()
                        if rn and rn not in seen_r:
                            seen_r.add(rn)
                            discovered_repos.append(rn)
            for lk in pc_locks.get("locks", []):
                rn = (lk.get("repo") or "").strip()
                if rn and rn not in seen_r:
                    seen_r.add(rn)
                    discovered_repos.append(rn)
            for ep in pc_eps:
                rn = (ep.get("repo") or "").strip()
                if rn and rn not in seen_r:
                    seen_r.add(rn)
                    discovered_repos.append(rn)
            repos = discovered_repos
            pc_edges = _query_proofcore_call_edges(conn, repos, limit=12)
            enum_terms = list(q_tokens) + [t for t in tables[:6]] + [eh for eh in ep_hints[:6]]
            pc_enums = _query_proofcore_enums(conn, enum_terms, limit=12)
            l2_data = {
                "chains": [
                    {"id": c["id"], "path": c["path"], "title": c["title"], "triggers": c["triggers"], "score": c["score"]}
                    for c in chain_cards
                ],
                "impact_hubs": [
                    {"id": c["id"], "path": c["path"], "title": c["title"], "score": c["score"]}
                    for c in impact_cards
                ],
                "proofcore_tables": pc_tables,
                "proofcore_locks": pc_locks["locks"][:20],
                "wrongtype_risks": pc_locks["wrongtype_risks"],
                "proofcore_entrypoints": pc_eps,
                "proofcore_call_edges": pc_edges,
                "proofcore_enums": pc_enums,
            }

        l3_data: Dict[str, Any] = {}
        if depth in ("l3", "all"):
            prd_row = conn.execute(
                "SELECT body FROM kb_cards WHERE path LIKE '%prd-blindspot-probes.md' LIMIT 1"
            ).fetchone()
            td_row = conn.execute(
                "SELECT body FROM kb_cards WHERE path LIKE '%tech-design-mustcovers.md' LIMIT 1"
            ).fetchone()
            red_row = conn.execute(
                "SELECT body FROM kb_cards WHERE path LIKE '%redline-router.md' LIMIT 1"
            ).fetchone()

            landmines_parsed = _extract_landmines_from_cards(landmine_cards, q_tokens, hit_trg_set)
            prd_probes = _extract_tagged_sections(
                prd_row["body"] if prd_row else "", r"PRD-\d{2}", hit_trg_set, q_tokens, max_items=7
            )
            td_items = _extract_tagged_sections(
                td_row["body"] if td_row else "", r"TD-\d{2}", hit_trg_set, q_tokens, max_items=7
            )
            redlines = _extract_tagged_sections(
                red_row["body"] if red_row else "", r"TRG-\d{2}", hit_trg_set, q_tokens, max_items=7
            )
            if hit_trg_set:
                redlines = [r for r in redlines if r["code"] in hit_trg_set]
            e1_items = _collect_e1_preflight(conn, hit_trg_set, q_tokens, trigger_catalog)
            e1_structured = _query_e1_runtime(
                e1_all,
                triggers=hit_triggers,
                tables=tables[:8],
                repos=list(dict.fromkeys(repos))[:8],
                endpoints=[ep.get("name", "") for ep in (l2_data.get("proofcore_entrypoints") or [])[:8]],
                query_tokens=q_tokens,
                limit=10,
            )
            cs_terms = _build_comment_signal_terms(tables, q_tokens, ep_hints, l2_data)
            comment_signals = _query_comment_signals(
                conn,
                repos=list(dict.fromkeys(repos))[:6] if repos else None,
                terms=cs_terms[:10] if cs_terms else None,
                kinds=["warning_comment", "commented_guard"],
                limit=5,
            ) if cs_terms else []

            known_gaps = [
                {
                    "id": g["id"],
                    "title": g["title"],
                    "detail": g["detail"],
                    "matched_on": g["matched_on"],
                    **({"uncloned_repos": g["uncloned_repos"]} if "uncloned_repos" in g else {}),
                }
                for g in cap_gaps
            ]

            diverged_warnings = [
                {
                    "repo": r["repo"],
                    "workspace_branch": r["workspace_branch"],
                    "ahead_of_master": int(r.get("ahead_of_master") or 0),
                    "master_sha": (r["master_sha"] or "")[:9],
                }
                for rn in dict.fromkeys(repos)
                if rn in repo_map and int(repo_map[rn].get("ahead_of_master") or 0) > 0
                for r in [repo_map[rn]]
            ]

            l3_data = {
                "landmine_cards": [
                    {"id": c["id"], "path": c["path"], "title": c["title"]}
                    for c in landmine_cards
                ],
                "live_bugs": landmines_parsed["live_bugs"],
                "latent_traps": landmines_parsed["latent_traps"],
                "prd_blindspot_probes": prd_probes,
                "tech_design_mustcovers": td_items,
                "redlines": redlines,
                "e1_preflight": e1_items,
                "e1_runtime": e1_structured,
                "comment_signals": comment_signals,
                "known_gaps": known_gaps,
                "diverged_workspace_repos": diverged_warnings,
            }

        return {
            "project_name": cfg.project_name,
            "query": query,
            "depth": depth,
            "matched": True,
            "L1": l1_data,
            "L2": l2_data,
            "L3": l3_data,
        }
    finally:
        conn.close()


def format_explore_md(res: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# ProofKB Progressive Exploration: `{res['query']}` (depth={res['depth']})")
    lines.append("")

    if not res.get("matched", True):
        lines.append("> No matching domains, triggers, tables, or KB cards were found. Try a domain term, SQL table name, or trigger ID (e.g. `TRG-01`), or start from `INDEX.md`.")
        return "\n".join(lines).strip() + "\n"

    l1 = res["L1"]
    lines.append("## L1 · Scope, Domains & Polysemy Disambiguation")
    if l1["triggers"]:
        trg_str = ", ".join(f"`{t['id']}` {t['title']}" for t in l1["triggers"])
        lines.append(f"- **Matched triggers**: {trg_str}")
    else:
        lines.append("- **Matched triggers**: (none explicitly fired; showing full-text matches)")
    if l1["domains"]:
        lines.append("- **Matched domains (`02-domains/`)**:")
        for d in l1["domains"]:
            lines.append(f"  - `{d['path']}` — {d['title']} (score={d['score']})")
    if l1["glossary"]:
        lines.append("- **Glossary & polysemy (`01-glossary/`)**:")
        for g in l1["glossary"]:
            lines.append(f"  - `{g['path']}` — {g['title']}")
            for h in g["highlights"]:
                lines.append(f"    - {h}")
    lines.append("")

    l2 = res.get("L2") or {}
    if l2:
        lines.append("## L2 · Active Business Chains & ProofCore Machine Blast Radius")
        if l2.get("chains"):
            lines.append("### Active Chains (`03-chains/`)")
            for c in l2["chains"]:
                lines.append(f"- `{c['path']}` — {c['title']} ({', '.join(c['triggers'])})")
        if l2.get("impact_hubs"):
            lines.append("### Impact Hubs (`04-impact/`)")
            for c in l2["impact_hubs"]:
                lines.append(f"- `{c['path']}` — {c['title']}")

        if l2.get("wrongtype_risks"):
            lines.append("")
            lines.append("### 🚨 Multi-Protocol Lock `WRONGTYPE` Collision Alert (ProofCore Live)")
            for wt in l2["wrongtype_risks"]:
                lines.append(
                    f"- **Lock prefix `{wt['normalized_key']}`** uses conflicting protocols `{', '.join(wt['protocols'])}` "
                    f"(repos: `{', '.join(wt['repos'])}`)"
                )
                for occ in wt["occurrences"][:6]:
                    lines.append(
                        f"  - `{occ['repo']}@{occ['master_sha']}` `{occ['file_path']}:{occ['line_no']}` "
                        f"[{occ['lock_protocol']}] key=`{occ['lock_key']}`"
                    )

        if l2.get("proofcore_tables"):
            lines.append("")
            lines.append("### Cross-Repo Shared Table Writers, ORM Entities & Readers (ProofCore)")
            for tb in l2["proofcore_tables"]:
                e1_tag = f" `[E1 {tb['e1_status']}]`" if tb.get("e1_status") else ""
                lines.append(f"- **Table `{tb['table']}`**{e1_tag} ({tb['total_refs']} refs)")
                for w in tb["writers"][:6]:
                    mstr = ", ".join(f"{k}:{v}" for k, v in w["modes"].items())
                    div_tag = " `[unmerged local branch]`" if w["diverged"] else ""
                    lines.append(
                        f"  - WRITE `{w['repo']}@{w['master_sha']}` ({w['lang']}, {mstr}){div_tag} -> {'; '.join(w['samples'][:2])}"
                    )
                if tb.get("orm_only"):
                    olist = ", ".join(f"`{o['repo']}@{o['master_sha']}`" for o in tb["orm_only"][:5])
                    lines.append(f"  - ORM entity repos (no direct write detected, verify callers): {olist}")
                if tb["readers"]:
                    rlist = ", ".join(f"`{r['repo']}@{r['master_sha']}`" for r in tb["readers"][:5])
                    lines.append(f"  - READ-ONLY repos: {rlist}")

        if l2.get("proofcore_locks"):
            lines.append("")
            lines.append("### Related Locks (ProofCore)")
            for lk in l2["proofcore_locks"][:12]:
                msha = lk.get("master_sha") or ""
                sha = msha if msha == "working_tree" else msha[:9]
                occ = f" (×{lk['occurrences']})" if int(lk.get("occurrences") or 1) > 1 else ""
                lines.append(
                    f"- `{lk['repo']}@{sha}` `{lk['file_path']}:{lk['line_no']}` "
                    f"[{lk['lock_protocol']}] `{lk['lock_key']}`{occ}"
                )

        if l2.get("proofcore_entrypoints"):
            lines.append("")
            lines.append("### Related Entrypoints / Jobs / MQ / FE Calls (ProofCore)")
            for ep in l2["proofcore_entrypoints"][:12]:
                e1_tag = f" `[E1 {ep['e1_status']}]`" if ep.get("e1_status") else ""
                doc_part = f" — {ep['doc_comment']}" if ep.get("doc_comment") else ""
                lines.append(
                    f"- `[{ep['kind']}]` `{ep['name']}`{e1_tag}{doc_part} — `{ep['repo']}@{ep['master_sha']}` `{ep['file_path']}:{ep['line_no']}`"
                )

        ce = l2.get("proofcore_call_edges") or {}
        if ce.get("upstream_callers") or ce.get("downstream_callees"):
            lines.append("")
            lines.append("### Cross-Repo Call Edges (`call_edges`)")
            for e in ce.get("upstream_callers", [])[:6]:
                lines.append(
                    f"- Upstream `{e['caller_repo']}` -> `{e['target_repo']}` [{e['edge_kind']}] ({e.get('edge_count', 1)}x, e.g. `{e.get('sample_symbol', e.get('target_symbol', ''))}`)"
                )
            for e in ce.get("downstream_callees", [])[:6]:
                lines.append(
                    f"- Downstream `{e['caller_repo']}` -> `{e['target_repo']}` [{e['edge_kind']}] ({e.get('edge_count', 1)}x, e.g. `{e.get('sample_symbol', e.get('target_symbol', ''))}`)"
                )

        if l2.get("proofcore_enums"):
            lines.append("")
            lines.append("### Related Enums & Constants (`enums_constants`)")
            for en in l2["proofcore_enums"][:8]:
                val_part = f" = `{en['code_val']}`" if str(en.get("code_val") or "").strip() else ""
                doc_part = f" — {en['doc_comment']}" if en.get("doc_comment") else ""
                lines.append(
                    f"- `{en['group_name']}.{en['symbol']}`{val_part}{doc_part} (`{en['repo']}` `{en['file_path']}:{en['line_no']}`)"
                )
        lines.append("")

    l3 = res.get("L3") or {}
    if l3:
        lines.append("## L3 · Landmines, PRD Blindspot Probes & Tech-Design Must-Covers")
        if l3.get("landmine_cards"):
            lines.append("- **Matched landmine cards**: " + ", ".join(f"`{c['path']}`" for c in l3["landmine_cards"]))
        if l3.get("live_bugs"):
            lines.append("### Active Production Defects (`LIVE-BUG`)")
            for b in l3["live_bugs"][:6]:
                lines.append(f"- **{b['id']}** (`{b['source']}`): {b['summary']}")
        if l3.get("latent_traps"):
            lines.append("### Modification / Reuse Traps (`LATENT-TRAP`)")
            for b in l3["latent_traps"][:8]:
                lines.append(f"- **{b['id']}** (`{b['source']}`): {b['summary']}")
        if l3.get("prd_blindspot_probes"):
            lines.append("### PRD Blindspot Probes (`05-playbooks/prd-blindspot-probes.md`)")
            for p in l3["prd_blindspot_probes"]:
                lines.append(f"- **{p['code']}** {p['heading']}")
                if p["summary"]:
                    lines.append(f"  - {p['summary']}")
        if l3.get("tech_design_mustcovers"):
            lines.append("### Tech-Design Must-Covers (`05-playbooks/tech-design-mustcovers.md`)")
            for td in l3["tech_design_mustcovers"]:
                lines.append(f"- **{td['code']}** {td['heading']}")
                if td["summary"]:
                    lines.append(f"  - {td['summary']}")
        if l3.get("redlines"):
            lines.append("### Engineering Redlines (`05-playbooks/redline-router.md`)")
            for rl in l3["redlines"]:
                lines.append(f"- **{rl['code']}** {rl['heading']}: {rl['summary']}")
        if l3.get("e1_runtime"):
            lines.append("### Structured E1 Runtime Status (`e1_runtime`)")
            for it in l3["e1_runtime"]:
                hint = f" | Action: {it['action_hint']}" if it.get("action_hint") else ""
                lines.append(f"- `[E1 {it['status']}]` **[{it['resource_type']}] `{it['name']}`**: {it['evidence']}{hint}")
        if l3.get("e1_preflight"):
            lines.append("### E1 Runtime Preflight (`04-impact/e1-runtime-card.md`)")
            for item in l3["e1_preflight"]:
                lines.append(f"- {item}")
        if l3.get("comment_signals"):
            lines.append("### Comment Risk Signals (Non-Executable Comments · `comment_signals`)")
            lines.append("> Extracted strictly from source comment nodes — NOT live executable code.")
            for cs in l3["comment_signals"]:
                lines.append(
                    f"- `[{cs['signal_kind']}]` `{cs['repo']}` `{cs['file_path']}:{cs['line_no']}` — {cs['snippet']}"
                )
        if l3.get("diverged_workspace_repos"):
            lines.append("### Unmerged Local Workspace Branch Warnings")
            for dv in l3["diverged_workspace_repos"]:
                ahead = f", ahead=+{dv['ahead_of_master']}" if dv.get("ahead_of_master") else ""
                lines.append(
                    f"- `{dv['repo']}` is on local branch `{dv['workspace_branch']}`{ahead} (default=`{dv['master_sha']}`; ProofCore indexes the default branch only)"
                )
        if l3.get("known_gaps"):
            lines.append("### ⚠️ Matched Known Gaps (`known_gap`)")
            for g in l3["known_gaps"]:
                lines.append(f"- **{g['title']}** (matched `{g['matched_on']}`): {g['detail']}")

    return "\n".join(lines).strip() + "\n"


def _resolve_repo_filter(
    repo_in: str,
    repo_map: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    r_clean = repo_in.strip()
    if not r_clean:
        return None, []
    if r_clean in repo_map:
        return repo_map[r_clean], []
    r_low = r_clean.lower()
    for rn, info in repo_map.items():
        if rn.lower() == r_low:
            return info, []

    suffix_hits = [
        info for rn, info in repo_map.items()
        if rn.lower().endswith("__" + r_low) or rn.lower().endswith("/" + r_low)
    ]
    sub_hits = [info for rn, info in repo_map.items() if r_low in rn.lower()]
    active_sub_hits = [info for info in sub_hits if info.get("status") == "active"]
    if len(suffix_hits) == 1 and (suffix_hits[0].get("status") == "active" or not active_sub_hits):
        return suffix_hits[0], []

    if not sub_hits:
        return None, []

    def _repo_rank(info: Dict[str, Any]) -> Tuple[int, int, int, str]:
        rn_low = info["repo"].lower()
        status_prio = {"active": 0, "uncloned_known_gap": 1, "dormant": 2, "empty": 3}.get(info.get("status", ""), 4)
        is_suffix = 0 if (rn_low.endswith("__" + r_low) or rn_low.endswith("/" + r_low)) else 1
        return (status_prio, is_suffix, -int(info.get("scanned_files") or 0), rn_low)

    sub_hits.sort(key=_repo_rank)
    picked = sub_hits[0]
    ambiguous = [h["repo"] for h in sub_hits if h["repo"] != picked["repo"]]
    return picked, ambiguous


def run_impact(
    kb_root: Optional[pathlib.Path] = None,
    table: Optional[str] = None,
    lock: Optional[str] = None,
    trigger: Optional[str] = None,
    repo: Optional[str] = None,
    endpoint: Optional[str] = None,
    enum: Optional[str] = None,
    config: Optional[KBConfig] = None,
    config_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    cfg = config or load_config(config_path=config_path, kb_root=kb_root)
    trigger_catalog = cfg.triggers
    conn = get_db_conn(cfg.out_dir)
    try:
        repo_map = _load_repo_sha_map(conn)
        out: Dict[str, Any] = {
            "project_name": cfg.project_name,
            "filters": {
                "table": table,
                "lock": lock,
                "trigger": trigger,
                "repo": repo,
                "endpoint": endpoint,
                "enum": enum,
            },
            "tables": [],
            "locks": [],
            "wrongtype_risks": [],
            "entrypoints": [],
            "call_edges": {"upstream_callers": [], "downstream_callees": []},
            "repo_info": None,
            "repo_tables": [],
            "ambiguous_repo_matches": [],
            "repo_not_found": None,
            "enums": [],
            "e1_runtime": [],
            "comment_signals": [],
            "kb_cards": [],
        }
        e1_all = _load_e1_runtime(conn)

        card_rows_by_id: Dict[str, sqlite3.Row] = {}
        filter_card_sets: List[Set[str]] = []

        def record_filter_cards(rows: Sequence[sqlite3.Row]) -> None:
            ids: Set[str] = set()
            for r in rows:
                cid = r["id"]
                ids.add(cid)
                if cid not in card_rows_by_id:
                    card_rows_by_id[cid] = r
            filter_card_sets.append(ids)

        resolved_repo_name: Optional[str] = None
        matched_repo: Optional[Dict[str, Any]] = None
        t_query_for_inter: Optional[str] = None
        if repo:
            matched_repo, ambiguous = _resolve_repo_filter(repo, repo_map)
            out["ambiguous_repo_matches"] = ambiguous[:15]
            if matched_repo:
                resolved_repo_name = matched_repo["repo"]
                out["repo_info"] = matched_repo
            else:
                out["repo_not_found"] = repo
                return out

        if table:
            t_norm = normalize_table_name(None, table, cfg.preserve_schema_prefixes)
            t_query = t_norm or table.strip().strip("`\"'").lower()
            t_query_for_inter = t_query
            exact = _query_proofcore_for_tables(
                conn, [t_query], repo_map, max_tables=1, repo_filter=resolved_repo_name
            )
            if exact and "." not in t_query:
                esc_bare = _escape_like(t_query)
                sib_sql = "SELECT DISTINCT table_name FROM table_refs WHERE table_name LIKE ? ESCAPE '\\'"
                sib_params: List[Any] = [f"%.{esc_bare}"]
                if resolved_repo_name:
                    sib_sql += " AND repo = ?"
                    sib_params.append(resolved_repo_name)
                sib_tbls = [r[0] for r in conn.execute(sib_sql + " ORDER BY table_name LIMIT 4", sib_params).fetchall()]
                if sib_tbls:
                    exact.extend(
                        _query_proofcore_for_tables(
                            conn, sib_tbls, repo_map, max_tables=4, repo_filter=resolved_repo_name
                        )
                    )
            if not exact and t_norm:
                esc_q = _escape_like(t_query)
                sub_sql = "SELECT DISTINCT table_name FROM table_refs WHERE table_name LIKE ? ESCAPE '\\'"
                sub_params: List[Any] = [f"%{esc_q}%"]
                if resolved_repo_name:
                    sub_sql += " AND repo = ?"
                    sub_params.append(resolved_repo_name)
                cand_tbls = [
                    r[0]
                    for r in conn.execute(sub_sql + " ORDER BY table_name LIMIT 8", sub_params).fetchall()
                ]
                exact = _query_proofcore_for_tables(
                    conn, cand_tbls, repo_map, max_tables=8, repo_filter=resolved_repo_name
                )
            out["tables"].extend(exact)
            if t_norm:
                lk_res = _query_proofcore_locks(
                    conn, [], [t_query], [], repo_map,
                    trigger_catalog=trigger_catalog,
                    fuzzy_generic_tables=True,
                )
                locks_for_tbl = lk_res["locks"]
                wt_for_tbl = lk_res["wrongtype_risks"]
                if resolved_repo_name:
                    locks_for_tbl = [lk for lk in locks_for_tbl if lk["repo"] == resolved_repo_name]
                    wt_for_tbl = [wt for wt in wt_for_tbl if resolved_repo_name in (wt.get("repos") or [])]
                out["locks"].extend(locks_for_tbl)
                out["wrongtype_risks"].extend(wt_for_tbl)
                esc_t = _escape_like(t_query)
                record_filter_cards(
                    conn.execute(
                        "SELECT * FROM kb_cards WHERE lower(tables_json) LIKE ? ESCAPE '\\' OR lower(body) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                        (f'%"{esc_t}"%', f"%{esc_t}%"),
                    ).fetchall()
                )
                out["enums"].extend(_query_proofcore_enums(conn, [t_query], repo_filter=resolved_repo_name, limit=12))
                writer_repos = [
                    w["repo"] for tb in exact for w in tb.get("writers", [])
                ]
                if writer_repos and not resolved_repo_name:
                    out["call_edges"] = _query_proofcore_call_edges(conn, writer_repos[:6], limit=15)

        if lock:
            lk_res = _query_proofcore_locks(
                conn, [lock], [], [], repo_map, trigger_catalog=trigger_catalog
            )
            locks_for_lk = lk_res["locks"]
            wt_for_lk = lk_res["wrongtype_risks"]
            if resolved_repo_name:
                locks_for_lk = [lk for lk in locks_for_lk if lk["repo"] == resolved_repo_name]
                wt_for_lk = [wt for wt in wt_for_lk if resolved_repo_name in (wt.get("repos") or [])]
            out["locks"].extend(locks_for_lk)
            out["wrongtype_risks"].extend(wt_for_lk)
            norm = normalize_lock_prefix(lock)
            if len(norm) >= 3:
                esc_n = _escape_like(norm)
                record_filter_cards(
                    conn.execute(
                        "SELECT * FROM kb_cards WHERE lower(locks_json) LIKE ? ESCAPE '\\' OR lower(body) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                        (f"%{esc_n}%", f"%{esc_n}%"),
                    ).fetchall()
                )

        if trigger:
            trg_up = trigger.strip().upper()
            trg_info = trigger_catalog.get(trg_up, {})
            esc_trg = _escape_like(trg_up)
            trg_card_rows = conn.execute(
                "SELECT * FROM kb_cards WHERE upper(triggers_json) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                (f'%"{esc_trg}"%',),
            ).fetchall()
            if trg_info or trg_card_rows:
                trg_tables: List[str] = list(trg_info.get("tables", []))
                trg_locks: List[str] = list(trg_info.get("locks", []))
                trg_repos: List[str] = []
                record_filter_cards(trg_card_rows)
                for r in trg_card_rows:
                    trg_tables.extend(json.loads(r["tables_json"] or "[]"))
                    trg_locks.extend(json.loads(r["locks_json"] or "[]"))
                    for rp in json.loads(r["repos_json"] or "[]"):
                        trg_repos.append(rp.split("@")[0].strip())
                out["tables"].extend(
                    _query_proofcore_for_tables(
                        conn, trg_tables, repo_map, max_tables=8, repo_filter=resolved_repo_name
                    )
                )
                lk_res = _query_proofcore_locks(
                    conn, trg_locks, trg_tables, trg_repos, repo_map,
                    trigger_catalog=trigger_catalog,
                    active_triggers=[trg_up],
                )
                out["locks"].extend(lk_res["locks"])
                out["wrongtype_risks"].extend(lk_res["wrongtype_risks"])
                trg_hints = list(trg_info.get("entry_hints", [])) + trg_tables[:4]
                out["entrypoints"].extend(
                    _query_proofcore_entrypoints(conn, trg_hints, trg_repos, repo_map, limit=20)
                )
                out["call_edges"] = _query_proofcore_call_edges(conn, trg_repos[:6], limit=15)
                out["enums"].extend(_query_proofcore_enums(conn, trg_tables[:6], repo_filter=resolved_repo_name, limit=12))

        if matched_repo and resolved_repo_name:
            rn = resolved_repo_name
            tbl_rows = conn.execute(
                """
                SELECT table_name, access_mode, COUNT(*) AS cnt
                FROM table_refs WHERE repo = ?
                GROUP BY table_name, access_mode
                ORDER BY cnt DESC LIMIT 60
                """,
                (rn,),
            ).fetchall()
            tbl_grouped: Dict[str, Dict[str, int]] = collections.defaultdict(dict)
            for tr in tbl_rows:
                tbl_grouped[tr["table_name"]][tr["access_mode"]] = tr["cnt"]
            out["repo_tables"] = [
                {"table": t, "modes": m} for t, m in list(tbl_grouped.items())[:20]
            ]
            if not table and not lock:
                raw_repo_locks = [
                    {**dict(r), "master_sha": matched_repo.get("master_sha", "")}
                    for r in conn.execute(
                        """
                        SELECT * FROM locks WHERE repo = ?
                        ORDER BY CASE lock_protocol
                            WHEN 'redisson_hash' THEN 1
                            WHEN 'redis_string_setnx' THEN 2
                            WHEN 'redis_lua' THEN 3
                            ELSE 4 END, lock_key, line_no
                        LIMIT 200
                        """,
                        (rn,),
                    ).fetchall()
                ]
                out["locks"].extend(_dedup_display_locks(raw_repo_locks, limit=40))
                wt_pool = list(raw_repo_locks)
                seen_wt_ids = {r["id"] for r in wt_pool}
                checked_prefs: Set[str] = set()
                for rl in raw_repo_locks:
                    if rl["lock_protocol"] == "db_for_update":
                        continue
                    pref = normalize_lock_prefix(rl["lock_key"])
                    if len(pref) >= 5 and pref not in checked_prefs:
                        checked_prefs.add(pref)
                        esc_p = _escape_like(pref)
                        for xr in conn.execute(
                            "SELECT * FROM locks WHERE lock_protocol != 'db_for_update' AND lower(lock_key) LIKE ? ESCAPE '\\' LIMIT 60",
                            (f"%{esc_p}%",),
                        ).fetchall():
                            if xr["id"] not in seen_wt_ids:
                                seen_wt_ids.add(xr["id"])
                                d = dict(xr)
                                d["master_sha"] = repo_map.get(d["repo"], {}).get("master_sha", "")
                                wt_pool.append(d)
                out["wrongtype_risks"].extend(detect_wrongtype_risks(wt_pool))

            if not endpoint:
                msha = matched_repo.get("master_sha") or ""
                short_sha = msha if msha == "working_tree" else msha[:9]
                if t_query_for_inter:
                    bare_t = t_query_for_inter.split(".")[-1]
                    ep_terms = [bare_t, bare_t.replace("_", "")]
                    for part in bare_t.split("_"):
                        if len(part) >= 4 and part not in GENERIC_TBL_PART_STOPWORDS and part not in ep_terms:
                            ep_terms.append(part)
                    clauses = []
                    ep_p: List[Any] = [rn]
                    for et in ep_terms[:6]:
                        esc_et = _escape_like(et)
                        clauses.append("(lower(name) LIKE ? ESCAPE '\\' OR lower(file_path) LIKE ? ESCAPE '\\' OR lower(snippet) LIKE ? ESCAPE '\\')")
                        ep_p.extend([f"%{esc_et}%", f"%{esc_et}%", f"%{esc_et}%"])
                    if clauses:
                        out["entrypoints"].extend(
                            [
                                {**dict(r), "master_sha": short_sha}
                                for r in conn.execute(
                                    f"SELECT * FROM entrypoints WHERE repo = ? AND ({' OR '.join(clauses)}) ORDER BY kind, name LIMIT 25",
                                    ep_p,
                                ).fetchall()
                            ]
                        )
                elif not lock and not enum:
                    out["entrypoints"].extend(
                        [
                            {**dict(r), "master_sha": short_sha}
                            for r in conn.execute(
                                "SELECT * FROM entrypoints WHERE repo = ? ORDER BY kind, name LIMIT 30", (rn,)
                            ).fetchall()
                        ]
                    )
            out["call_edges"] = _query_proofcore_call_edges(conn, [rn], limit=20)
            if not enum and not table:
                has_doc_col = _column_exists(conn, "enums_constants", "doc_comment")
                doc_sel = "doc_comment" if has_doc_col else "'' AS doc_comment"
                out["enums"] = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT repo, group_name, code_val, symbol, file_path, line_no, {doc_sel} FROM enums_constants WHERE repo = ? ORDER BY group_name, code_val LIMIT 25",
                        (rn,),
                    ).fetchall()
                ]
            esc_rn = _escape_like(rn.lower())
            short_rn = rn.split("__")[-1].lower()
            esc_short = _escape_like(short_rn)
            record_filter_cards(
                conn.execute(
                    "SELECT * FROM kb_cards WHERE lower(repos_json) LIKE ? ESCAPE '\\' OR lower(body) LIKE ? ESCAPE '\\' OR lower(body) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                    (f"%{esc_rn}%", f"%{esc_rn}%", f"%{esc_short}%"),
                ).fetchall()
            )

        if endpoint:
            ep_clean = endpoint.split("?", 1)[0].strip().lower()
            if len(ep_clean) >= 2 and ep_clean not in ("%", "_"):
                esc_ep = _escape_like(ep_clean)
                ep_sql = """
                    SELECT * FROM entrypoints
                    WHERE (lower(name) LIKE ? ESCAPE '\\' OR lower(snippet) LIKE ? ESCAPE '\\' OR lower(file_path) LIKE ? ESCAPE '\\')
                """
                ep_params: List[Any] = [f"%{esc_ep}%", f"%{esc_ep}%", f"%{esc_ep}%"]
                if resolved_repo_name:
                    ep_sql += " AND repo = ?"
                    ep_params.append(resolved_repo_name)
                rows = conn.execute(ep_sql + " ORDER BY kind, repo, file_path LIMIT 40", ep_params).fetchall()
                for r in rows:
                    d = dict(r)
                    msha = repo_map.get(d["repo"], {}).get("master_sha") or ""
                    d["master_sha"] = msha if msha == "working_tree" else msha[:9]
                    out["entrypoints"].append(d)
                out["call_edges"] = _query_proofcore_call_edges(conn, [], endpoint=ep_clean, limit=25)
                record_filter_cards(
                    conn.execute(
                        "SELECT * FROM kb_cards WHERE lower(body) LIKE ? ESCAPE '\\' OR lower(keywords_json) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                        (f"%{esc_ep}%", f"%{esc_ep}%"),
                    ).fetchall()
                )

        if enum:
            en_clean = enum.strip()
            if len(en_clean) >= 2 and en_clean not in ("%", "_"):
                out["enums"] = _query_proofcore_enums(conn, [en_clean], repo_filter=resolved_repo_name, limit=40)
                esc_en = _escape_like(en_clean.lower())
                record_filter_cards(
                    conn.execute(
                        "SELECT * FROM kb_cards WHERE lower(body) LIKE ? ESCAPE '\\' OR lower(keywords_json) LIKE ? ESCAPE '\\' ORDER BY layer, path",
                        (f"%{esc_en}%", f"%{esc_en}%"),
                    ).fetchall()
                )

        if filter_card_sets:
            final_ids = set(filter_card_sets[0])
            for s in filter_card_sets[1:]:
                final_ids.intersection_update(s)
            ordered_rows = sorted(
                (card_rows_by_id[cid] for cid in final_ids),
                key=lambda r: (r["layer"], r["path"]),
            )
            for r in ordered_rows:
                out["kb_cards"].append(
                    {
                        "id": r["id"],
                        "layer": r["layer"],
                        "kind": r["kind"],
                        "path": r["path"],
                        "title": r["title"],
                    }
                )

        wt_by_key: Dict[str, Dict[str, Any]] = {}
        for wt in out["wrongtype_risks"]:
            wt_by_key[wt["normalized_key"]] = wt
        out["wrongtype_risks"] = list(wt_by_key.values())

        _annotate_tables_with_e1(out["tables"], e1_all)
        _annotate_entrypoints_with_e1(out["entrypoints"], e1_all)

        e1_tbls = [t_query_for_inter] if t_query_for_inter else [tb["table"] for tb in out["tables"][:6]]
        e1_repos = [resolved_repo_name] if resolved_repo_name else []
        e1_eps = [endpoint.split("?", 1)[0].strip()] if endpoint else [ep["name"] for ep in out["entrypoints"][:6]]
        e1_trgs = [trigger.strip().upper()] if trigger else []
        e1_qtoks: Set[str] = set()
        if lock:
            e1_qtoks.add(lock.strip().lower())
        if enum:
            e1_qtoks.add(enum.strip().lower())
        out["e1_runtime"] = _query_e1_runtime(
            e1_all,
            triggers=e1_trgs,
            tables=e1_tbls,
            repos=e1_repos,
            endpoints=e1_eps,
            query_tokens=e1_qtoks,
            limit=12,
        )

        cs_terms: List[str] = []
        if t_query_for_inter:
            cs_terms.append(t_query_for_inter.split(".")[-1])
        if lock:
            cs_terms.append(normalize_lock_prefix(lock) or lock)
        if endpoint:
            cs_terms.append(endpoint.split("?", 1)[0].strip())
        if enum:
            cs_terms.append(enum.strip())
        cs_repos = [resolved_repo_name] if resolved_repo_name else None
        if cs_repos or cs_terms:
            out["comment_signals"] = _query_comment_signals(
                conn,
                repos=cs_repos,
                terms=cs_terms or None,
                limit=8,
            )

        return out
    finally:
        conn.close()


def format_impact_md(res: Dict[str, Any]) -> str:
    f = res["filters"]
    active_f = ", ".join(f"{k}=`{v}`" for k, v in f.items() if v)
    lines: List[str] = [f"# Reverse Blast-Radius Impact Report ({active_f})", ""]

    if res.get("repo_not_found"):
        lines.append(
            f"> ⚠️ **Repository not found**: `{res['repo_not_found']}` did not match any repository in ProofCore. "
            "Check `repo-catalog.json` or run `build_proofcore.py`."
        )
        lines.append("")
        return "\n".join(lines).strip() + "\n"

    if res.get("ambiguous_repo_matches"):
        amb = ", ".join(f"`{r}`" for r in res["ambiguous_repo_matches"][:8])
        lines.append(
            f"> ⚠️ **Multiple repos matched**: selected `{res['repo_info']['repo'] if res.get('repo_info') else ''}`; "
            f"other candidates: {amb}"
        )
        lines.append("")

    if res.get("repo_info"):
        ri = res["repo_info"]
        lines.append("## Repository Snapshot")
        if ri.get("status") == "uncloned_known_gap":
            lines.append(
                f"> ⚠️ **UNSCANNED / KNOWN_GAP**: `{ri['repo']}` is registered as an uncloned service; "
                "0 static refs do NOT imply zero blast radius. Verify runtime facts before changing shared dependencies."
            )
            lines.append(
                f"- **repo**: `{ri['repo']}` ({ri['category']}/{ri['lang']}) | status=`{ri['status']}` | rel_path=`{ri['rel_path']}`"
            )
        else:
            if ri.get("status") == "dormant":
                lines.append(
                    f"> ⚠️ **DORMANT / UNSCANNED**: `{ri['repo']}` is dormant (`master_date={ri.get('master_date') or 'N/A'}`, `scanned_files=0`)."
                )
            msha = ri.get("master_sha") or ""
            sha_disp = msha if msha == "working_tree" else msha[:12]
            ref_part = f"ref=`{ri['default_ref']}` @ `{sha_disp}` ({ri['master_date']})" if ri.get("default_ref") else "ref=N/A"
            lines.append(
                f"- **repo**: `{ri['repo']}` ({ri['category']}/{ri['lang']}) | status=`{ri['status']}` | {ref_part}"
            )
            wb = ri.get("workspace_branch") or "N/A"
            lines.append(
                f"- **workspace**: branch=`{wb}` | ahead={int(ri.get('ahead_of_master') or 0)} | behind={int(ri.get('behind_master') or 0)} | scanned_files={ri['scanned_files']}"
            )
        if res.get("repo_tables"):
            lines.append("- **Tables accessed by this repo (Top 20)**:")
            for rt in res["repo_tables"]:
                mstr = ", ".join(f"{k}:{v}" for k, v in rt["modes"].items())
                lines.append(f"  - `{rt['table']}` ({mstr})")
        lines.append("")

    if res.get("wrongtype_risks"):
        lines.append("## 🚨 Multi-Protocol Distributed Lock `WRONGTYPE` Collision Risk")
        for wt in res["wrongtype_risks"]:
            lines.append(
                f"- **`{wt['normalized_key']}`**: conflicting protocols `{', '.join(wt['protocols'])}` across `{', '.join(wt['repos'])}`"
            )
            for occ in wt["occurrences"][:8]:
                lines.append(
                    f"  - `{occ['repo']}@{occ['master_sha']}` `{occ['file_path']}:{occ['line_no']}` [{occ['lock_protocol']}] `{occ['lock_key']}`"
                )
        lines.append("")

    if res.get("tables"):
        lines.append("## Cross-Repo Shared Table Blast Radius")
        for tb in res["tables"]:
            e1_tag = f" `[E1 {tb['e1_status']}]`" if tb.get("e1_status") else ""
            lines.append(f"### Table `{tb['table']}`{e1_tag} ({tb['total_refs']} refs)")
            if tb.get("e1_evidence"):
                hint_part = f" | Action: {tb['e1_action_hint']}" if tb.get("e1_action_hint") else ""
                lines.append(f"- **E1 Runtime**: {tb['e1_evidence']}{hint_part}")
            if tb["writers"]:
                lines.append("- **Writers (SQL / ORM)**:")
                for w in tb["writers"]:
                    mstr = ", ".join(f"{k}:{v}" for k, v in w["modes"].items())
                    lines.append(
                        f"  - `{w['repo']}@{w['master_sha']}` ({w['lang']}) [{mstr}] — {', '.join(w['samples'][:3])}"
                    )
            if tb.get("orm_only"):
                lines.append("- **ORM Entity Repos (no direct write found, verify callers)**:")
                for o in tb["orm_only"]:
                    mstr = ", ".join(f"{k}:{v}" for k, v in o["modes"].items())
                    lines.append(
                        f"  - `{o['repo']}@{o['master_sha']}` ({o['lang']}) [{mstr}] — {', '.join(o['samples'][:2])}"
                    )
            if tb["readers"]:
                lines.append("- **Read-Only Repos**:")
                for r in tb["readers"][:10]:
                    lines.append(
                        f"  - `{r['repo']}@{r['master_sha']}` ({r['lang']}, READ:{r['modes'].get('READ', 0)}) — {r['samples'][0]}"
                    )
        lines.append("")

    if res.get("locks"):
        lines.append("## Distributed & Row Locks")
        for lk in res["locks"][:25]:
            msha = lk.get("master_sha") or ""
            sha = msha if msha == "working_tree" else msha[:9]
            occ = f" (×{lk['occurrences']})" if int(lk.get("occurrences") or 1) > 1 else ""
            lines.append(
                f"- `[{lk['lock_protocol']}]` `{lk['lock_key']}`{occ} — `{lk['repo']}@{sha}` `{lk['file_path']}:{lk['line_no']}`"
            )
        lines.append("")

    ce = res.get("call_edges") or {}
    if ce.get("upstream_callers") or ce.get("downstream_callees"):
        lines.append("## Cross-Repo Call Edges (`call_edges`)")
        if ce.get("upstream_callers"):
            lines.append("- **Upstream Callers**:")
            for e in ce["upstream_callers"][:12]:
                sym = e.get("sample_symbol") or e.get("target_symbol") or ""
                loc = e.get("sample_loc") or f"{e.get('file_path', '')}:{e.get('line_no', '')}"
                cnt = f" ×{e['edge_count']}" if e.get("edge_count") else ""
                lines.append(
                    f"  - `{e['caller_repo']}` -> `{e['target_repo']}` `[{e['edge_kind']}]`{cnt} `{sym}` (`{loc}`)"
                )
        if ce.get("downstream_callees"):
            lines.append("- **Downstream Callees**:")
            for e in ce["downstream_callees"][:12]:
                sym = e.get("sample_symbol") or e.get("target_symbol") or ""
                loc = e.get("sample_loc") or f"{e.get('file_path', '')}:{e.get('line_no', '')}"
                cnt = f" ×{e['edge_count']}" if e.get("edge_count") else ""
                lines.append(
                    f"  - `{e['caller_repo']}` -> `{e['target_repo']}` `[{e['edge_kind']}]`{cnt} `{sym}` (`{loc}`)"
                )
        lines.append("")

    if res.get("entrypoints"):
        lines.append("## Related Entrypoints / Jobs / MQ / FE Calls")
        for ep in res["entrypoints"][:25]:
            e1_tag = f" `[E1 {ep['e1_status']}]`" if ep.get("e1_status") else ""
            doc_part = f" — {ep['doc_comment']}" if ep.get("doc_comment") else ""
            lines.append(
                f"- `[{ep['kind']}]` `{ep['name']}`{e1_tag}{doc_part} — `{ep['repo']}@{ep.get('master_sha', '')}` `{ep['file_path']}:{ep['line_no']}`"
            )
        lines.append("")

    if res.get("enums"):
        lines.append("## Enums & Constants (`enums_constants`)")
        for en in res["enums"][:25]:
            rp = f"`{en['repo']}` " if en.get("repo") else ""
            cv = str(en.get("code_val") or "").strip()
            val_part = f" = `{cv}`" if cv else ""
            doc_part = f" — {en['doc_comment']}" if en.get("doc_comment") else ""
            lines.append(
                f"- `{en['group_name']}.{en['symbol']}`{val_part}{doc_part} ({rp}`{en['file_path']}:{en['line_no']}`)"
            )
        lines.append("")

    if res.get("e1_runtime"):
        lines.append("## Structured E1 Runtime Status (`e1_runtime`)")
        for it in res["e1_runtime"]:
            hint = f" | Action: {it['action_hint']}" if it.get("action_hint") else ""
            lines.append(
                f"- `[E1 {it['status']}]` **[{it['resource_type']}] `{it['name']}`** ({it.get('cluster') or it.get('repo') or 'E1'}): {it['evidence']}{hint}"
            )
        lines.append("")

    if res.get("comment_signals"):
        lines.append("## Comment Risk Signals (Non-Executable Comments · `comment_signals`)")
        lines.append("> Extracted strictly from source comment nodes — NOT live executable code.")
        for cs in res["comment_signals"]:
            sym = f" (`{cs['symbol_hint']}`)" if cs.get("symbol_hint") else ""
            lines.append(
                f"- `[{cs['signal_kind']}]` `{cs['repo']}` `{cs['file_path']}:{cs['line_no']}`{sym} — {cs['snippet']}"
            )
        lines.append("")

    if res.get("kb_cards"):
        lines.append("## Related KB Cards")
        for c in res["kb_cards"]:
            lines.append(f"- `[{c['layer']}/{c['kind']}]` `{c['path']}` — {c['title']}")

    return "\n".join(lines).strip() + "\n"


def run_prd_check(
    kb_root: Optional[pathlib.Path] = None,
    requirement: str = "",
    config: Optional[KBConfig] = None,
    config_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    explored = run_explore(kb_root=kb_root, query=requirement, depth="all", config=config, config_path=config_path)
    l1 = explored["L1"]
    l2 = explored["L2"]
    l3 = explored["L3"]
    return {
        "project_name": explored.get("project_name", ""),
        "requirement": requirement,
        "matched": explored.get("matched", True),
        "triggers": l1["triggers"],
        "section_1_terminology_alignment": l1["glossary"],
        "section_2_active_tracks_and_writers": {
            "domains": l1["domains"],
            "chains": l2.get("chains", []),
            "impact_hubs": l2.get("impact_hubs", []),
            "cross_repo_writers": l2.get("proofcore_tables", []),
            "locks": l2.get("proofcore_locks", [])[:12],
            "wrongtype_risks": l2.get("wrongtype_risks", []),
            "entrypoints": l2.get("proofcore_entrypoints", [])[:12],
            "call_edges": l2.get("proofcore_call_edges", {"upstream_callers": [], "downstream_callees": []}),
            "enums": l2.get("proofcore_enums", [])[:10],
        },
        "section_3_landmines": {
            "cards": l3.get("landmine_cards", []),
            "live_bugs": l3.get("live_bugs", []),
            "latent_traps": l3.get("latent_traps", []),
        },
        "section_4_prd_blindspots": l3.get("prd_blindspot_probes", []),
        "section_5_tech_design_mustcovers": {
            "mustcovers": l3.get("tech_design_mustcovers", []),
            "redlines": l3.get("redlines", []),
        },
        "section_6_e1_preflight_and_boundaries": {
            "e1_preflight": l3.get("e1_preflight", []),
            "e1_runtime": l3.get("e1_runtime", []),
            "comment_signals": l3.get("comment_signals", []),
            "known_gaps": l3.get("known_gaps", []),
            "uncloned_known_gaps": l3.get("known_gaps", []),
            "diverged_workspace_repos": l3.get("diverged_workspace_repos", []),
        },
    }


def format_prd_check_md(card: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# Requirement Impact & Anti-Omission Alignment Card")
    lines.append(f"> **Requirement**: {card['requirement']}")
    if not card.get("matched", True):
        lines.append("> No matching triggers, domains, or tables were found. Refine with specific domain terms or table names, or check `INDEX.md`.")
        return "\n".join(lines).strip() + "\n"
    if card["triggers"]:
        lines.append(
            "> **Matched Triggers**: "
            + ", ".join(f"`{t['id']}` {t['title']}" for t in card["triggers"])
        )
    lines.append("")

    # Section 1
    lines.append("## 1. Terminology & Polysemy Alignment")
    if card["section_1_terminology_alignment"]:
        for g in card["section_1_terminology_alignment"]:
            lines.append(f"- **`{g['path']}`** ({g['title']})")
            for h in g["highlights"]:
                lines.append(f"  - {h}")
    else:
        lines.append("- No explicit polysemy alert triggered; review `01-glossary/README.md` if terms are ambiguous.")
    lines.append("")

    # Section 2
    s2 = card["section_2_active_tracks_and_writers"]
    lines.append("## 2. Active Chains & ProofCore Cross-Repo Writers / Locks / Call Edges")
    if s2.get("domains"):
        lines.append("- **Matched Domains (`02-domains/`)**: " + ", ".join(f"`{d['path']}`" for d in s2["domains"]))
    if s2["chains"]:
        lines.append("- **Active Chains (`03-chains/`)**:")
        for ch in s2["chains"]:
            lines.append(f"  - `{ch['path']}` — {ch['title']}")
    if s2.get("impact_hubs"):
        lines.append("- **Impact Hubs (`04-impact/`)**:")
        for ih in s2["impact_hubs"][:4]:
            lines.append(f"  - `{ih['path']}` — {ih['title']}")
    if s2["wrongtype_risks"]:
        lines.append("- **🚨 Multi-Protocol Lock `WRONGTYPE` Collision Alert**:")
        for wt in s2["wrongtype_risks"]:
            lines.append(
                f"  - `{wt['normalized_key']}`: `{', '.join(wt['protocols'])}` across `{', '.join(wt['repos'])}`"
            )
    if s2["cross_repo_writers"]:
        lines.append("- **ProofCore Cross-Repo Table Writers**:")
        for tb in s2["cross_repo_writers"][:6]:
            w_brief = ", ".join(f"`{w['repo']}@{w['master_sha']}`" for w in tb["writers"][:5])
            orm_brief = ", ".join(f"`{o['repo']}@{o['master_sha']}`" for o in tb.get("orm_only", [])[:4])
            e1_tag = f" `[E1 {tb['e1_status']}]`" if tb.get("e1_status") else ""
            line = f"  - Table `{tb['table']}`{e1_tag} ({tb['total_refs']} refs) writers: {w_brief or 'no direct write found'}"
            if orm_brief:
                line += f" | ORM entities: {orm_brief}"
            lines.append(line)
    if s2.get("locks"):
        lines.append("- **Distributed & Row Locks (Top 8)**:")
        for lk in s2["locks"][:8]:
            occ = f" ×{lk['occurrences']}" if int(lk.get("occurrences") or 1) > 1 else ""
            lines.append(
                f"  - `[{lk['lock_protocol']}]` `{lk['lock_key']}`{occ} (`{lk['repo']}` `{lk['file_path']}:{lk['line_no']}`)"
            )
    if s2["entrypoints"]:
        lines.append("- **Affected Entrypoints / Jobs / MQ / FE Calls (Top 8)**:")
        for ep in s2["entrypoints"][:8]:
            e1_tag = f" `[E1 {ep['e1_status']}]`" if ep.get("e1_status") else ""
            doc_part = f" — {ep['doc_comment']}" if ep.get("doc_comment") else ""
            lines.append(
                f"  - `[{ep['kind']}]` `{ep['name']}`{e1_tag}{doc_part} (`{ep['repo']}@{ep['master_sha']}` `{ep['file_path']}:{ep['line_no']}`)"
            )
    ce = s2.get("call_edges") or {}
    if ce.get("upstream_callers") or ce.get("downstream_callees"):
        seen_edges: Set[Tuple[str, str, str, str]] = set()
        deduped_edges: List[Dict[str, Any]] = []
        for e in ce.get("upstream_callers", [])[:4] + ce.get("downstream_callees", [])[:4]:
            ekey = (
                str(e.get("caller_repo", "")),
                str(e.get("target_repo", "")),
                str(e.get("edge_kind", "")),
                str(e.get("sample_symbol", "")),
            )
            if ekey not in seen_edges:
                seen_edges.add(ekey)
                deduped_edges.append(e)
        if deduped_edges:
            lines.append("- **Cross-Repo Call Edges (`call_edges`)**:")
            for e in deduped_edges:
                lines.append(
                    f"  - `{e['caller_repo']}` -> `{e['target_repo']}` `[{e['edge_kind']}]` ×{e.get('edge_count', 1)} (`{e.get('sample_symbol', '')}`)"
                )
    lines.append("")

    # Section 3
    s3 = card["section_3_landmines"]
    lines.append("## 3. High-Risk Landmines (`LIVE-BUG` vs `LATENT-TRAP`)")
    if s3["live_bugs"]:
        lines.append("- **`LIVE-BUG` (Existing production defects — do not mistake for intended behavior)**:")
        for b in s3["live_bugs"][:6]:
            lines.append(f"  - `{b['id']}` ({b['source']}): {b['summary']}")
    else:
        lines.append("- **`LIVE-BUG`**: No direct `LIVE-BUG` entries matched (verify `04-impact/landmines/README.md`).")
    if s3["latent_traps"]:
        lines.append("- **`LATENT-TRAP` (Triggered on modification / reuse / refactor)**:")
        for b in s3["latent_traps"][:8]:
            lines.append(f"  - `{b['id']}` ({b['source']}): {b['summary']}")
    lines.append("")

    # Section 4
    lines.append("## 4. PRD Blindspot Probes (Questions to Confirm with Product)")
    if card["section_4_prd_blindspots"]:
        for p in card["section_4_prd_blindspots"]:
            lines.append(f"- **{p['code']}** {p['heading']}")
            if p["summary"]:
                lines.append(f"  - {p['summary']}")
    else:
        lines.append("- Review `05-playbooks/prd-blindspot-probes.md` against this requirement.")
    lines.append("")

    # Section 5
    s5 = card["section_5_tech_design_mustcovers"]
    lines.append("## 5. Tech-Design Must-Covers & Engineering Redlines")
    if s5["mustcovers"]:
        for td in s5["mustcovers"]:
            lines.append(f"- **{td['code']}** {td['heading']}")
            if td["summary"]:
                lines.append(f"  - {td['summary']}")
    if s5["redlines"]:
        lines.append("- **Matched Engineering Redlines (`05-playbooks/redline-router.md`)**:")
        for rl in s5["redlines"][:6]:
            desc = f"{rl['heading']} — {rl['summary']}" if rl.get("summary") else rl["heading"]
            lines.append(f"  - **{rl['code']}**: {desc}")
    lines.append("")

    # Section 6
    s6 = card["section_6_e1_preflight_and_boundaries"]
    lines.append("## 6. E1 Runtime Preflight & Known Coverage Boundaries")
    if s6.get("e1_runtime"):
        lines.append("- **Structured E1 Runtime Status (`e1_runtime`)**:")
        for it in s6["e1_runtime"]:
            hint = f" | Action: {it['action_hint']}" if it.get("action_hint") else ""
            lines.append(
                f"  - `[E1 {it['status']}]` **[{it['resource_type']}] `{it['name']}`**: {it['evidence']}{hint}"
            )
    if s6["e1_preflight"]:
        for item in s6["e1_preflight"]:
            lines.append(f"- {item}")
    elif not s6.get("e1_runtime"):
        lines.append("- Check `04-impact/e1-runtime-card.md` for live environment switches, scheduled jobs, and traffic verification.")
    if s6.get("comment_signals"):
        lines.append("- **Source Comment Risk Signals (Non-Executable · `comment_signals`)**:")
        for cs in s6["comment_signals"]:
            lines.append(
                f"  - `[{cs['signal_kind']}]` `{cs['repo']}` `{cs['file_path']}:{cs['line_no']}` — {cs['snippet']}"
            )
    if s6["diverged_workspace_repos"]:
        lines.append("- **Unmerged Local Branch Isolation Warnings**:")
        for dv in s6["diverged_workspace_repos"]:
            ahead = f" (ahead=+{dv['ahead_of_master']})" if dv.get("ahead_of_master") else ""
            lines.append(
                f"  - `{dv['repo']}` local branch `{dv['workspace_branch']}`{ahead} (default=`{dv['master_sha']}`): do not treat unmerged local changes as live production baseline."
            )
    gaps = s6.get("known_gaps") or s6.get("uncloned_known_gaps") or []
    if gaps:
        lines.append("- **⚠️ Known Gaps / Uncovered Capabilities (`known_gap`)**:")
        for g in gaps:
            lines.append(f"  - **{g['title']}** (matched `{g['matched_on']}`): {g['detail']}")

    return "\n".join(lines).strip() + "\n"


def run_freshness(
    kb_root: Optional[pathlib.Path] = None,
    code_root: Optional[pathlib.Path] = None,
    config: Optional[KBConfig] = None,
    config_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    cfg = config or load_config(config_path=config_path, kb_root=kb_root, code_root=code_root)
    conn = get_db_conn(cfg.out_dir)
    try:
        return compute_freshness(conn, cfg.code_root, kb_root=cfg.kb_root)
    finally:
        conn.close()


def format_freshness_md(rep: Dict[str, Any]) -> str:
    s = rep["summary"]
    lines: List[str] = [
        "# KB Repo-Pin Freshness Report",
        f"- Checked cards: **{s['cards_checked']}** | Fresh pins: **{s['pins_fresh']}** | "
        f"Stale pins: **{s['pins_stale']}** | Unknown repos: **{s['pins_unknown_repo']}** | "
        f"Known gaps: **{s['pins_known_gap']}** | Unpinned: **{s['pins_unpinned']}**",
        "",
    ]
    non_fresh = [c for c in rep["cards"] if c["status"] != "fresh"]
    if non_fresh:
        lines.append("## Stale / Unknown / Unpinned Cards")
        for c in non_fresh:
            lines.append(f"- `{c['path']}` (`{c['status']}`):")
            for p in c["pins"]:
                if p["status"] != "fresh":
                    extra = f", commits_behind={p['commits_behind']}" if p.get("commits_behind") is not None else ""
                    msha = f" (default={p['master_sha']})" if p.get("master_sha") else ""
                    lines.append(
                        f"  - `{p['repo']}@{p.get('pinned_sha', '')}` -> **{p['status']}**{msha}{extra}"
                    )
    else:
        lines.append("All repo-pinned cards match the ProofCore baseline cleanly.")
    return "\n".join(lines).strip() + "\n"


# --- Validation Helpers ---

def _strip_code_for_links(md_text: str) -> str:
    out_lines: List[str] = []
    in_fence = False
    fence_marker = ""
    for line in md_text.splitlines():
        st = line.lstrip()
        if not in_fence:
            m = re.match(r"^(`{3,}|~{3,})", st)
            if m:
                in_fence = True
                fence_marker = m.group(1)[0] * len(m.group(1))
                out_lines.append("")
                continue
            cleaned = re.sub(r"`[^`\n]+`", " ", line)
            out_lines.append(cleaned)
        else:
            if st.startswith(fence_marker) and st.strip(fence_marker[0]).strip() == "":
                in_fence = False
                fence_marker = ""
            out_lines.append("")
    return "\n".join(out_lines)


def _github_slug_variants(heading_text: str) -> Tuple[str, str]:
    t = heading_text.strip()
    t = re.sub(r"\s+#+\s*$", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("`", "").replace("**", "").replace("__", "")
    t = t.lower()
    t = re.sub(r"[^\w\s-]", "", t, flags=re.UNICODE)
    gfm = re.sub(r"\s", "-", t.strip())
    collapsed = re.sub(r"-+", "-", gfm).strip("-")
    return gfm, collapsed


def extract_markdown_anchors(md_text: str) -> Set[str]:
    anchors: Set[str] = set()
    counts: Dict[str, int] = collections.Counter()
    in_fence = False
    fence_ch = ""

    for line in md_text.splitlines():
        st = line.lstrip()
        if not in_fence:
            mf = re.match(r"^(`{3,}|~{3,})", st)
            if mf:
                in_fence = True
                fence_ch = mf.group(1)
                continue
        else:
            if st.startswith(fence_ch) and st.strip(fence_ch[0]).strip() == "":
                in_fence = False
            continue

        for am in re.finditer(r'<a\s+[^>]*(?:id|name)=["\']([^"\']+)["\']', line, re.IGNORECASE):
            anchors.add(am.group(1).strip().lower())

        mh = re.match(r"^#{1,6}\s+(.+)$", st)
        if mh:
            raw_h = mh.group(1)
            gfm, collapsed = _github_slug_variants(raw_h)
            if gfm:
                idx = counts[gfm]
                counts[gfm] += 1
                slug = gfm if idx == 0 else f"{gfm}-{idx}"
                anchors.add(slug)
            if collapsed:
                anchors.add(collapsed)
                if counts[gfm] > 1:
                    anchors.add(f"{collapsed}-{counts[gfm] - 1}")
    return anchors


RE_MD_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\n]+)\)")


def extract_relative_links(md_text: str) -> List[Tuple[int, str]]:
    cleaned = _strip_code_for_links(md_text)
    links: List[Tuple[int, str]] = []
    for lineno, line in enumerate(cleaned.splitlines(), start=1):
        for m in RE_MD_LINK.finditer(line):
            raw_target = m.group(2).strip()
            if raw_target.startswith("<") and ">" in raw_target:
                raw_target = raw_target[1 : raw_target.index(">")].strip()
            else:
                raw_target = raw_target.split()[0].strip()
            if not raw_target:
                continue
            low = raw_target.lower()
            if low.startswith(("http://", "https://", "mailto:", "tel:", "file://", "conversation://", "javascript:")):
                continue
            links.append((lineno, raw_target))
    return links


def run_validate(
    kb_root: Optional[pathlib.Path] = None,
    max_lines: Optional[int] = None,
    strict_size: bool = False,
    cards_only: bool = False,
    config: Optional[KBConfig] = None,
    config_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    cfg = config or load_config(config_path=config_path, kb_root=kb_root)
    eff_kb_root = (kb_root or cfg.kb_root).resolve()
    eff_max_lines = max_lines if max_lines is not None else cfg.max_card_lines
    hard_size_cap = max(350, eff_max_lines + 90)
    skip_dirs = _out_dir_skip_dirs(eff_kb_root, cfg.out_dir)

    valid_domains = resolve_valid_domains(cfg, eff_kb_root)
    valid_triggers = set(cfg.triggers.keys())
    forbidden_patterns = tuple(cfg.forbidden_link_patterns)
    require_nonempty = set(cfg.require_nonempty_tables)

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    md_files = discover_kb_markdown_files(eff_kb_root, extra_skip_dirs=skip_dirs)

    id_to_paths: Dict[str, List[str]] = collections.defaultdict(list)
    anchor_cache: Dict[pathlib.Path, Set[str]] = {}
    intra_kb_graph: Dict[str, Set[str]] = collections.defaultdict(set)
    all_kb_rel_paths: Set[str] = set()
    raw_texts_by_rel: Dict[str, str] = {}
    lm_id_locs: Dict[str, List[str]] = collections.defaultdict(list)

    def get_anchors(p: pathlib.Path) -> Set[str]:
        if p not in anchor_cache:
            txt = p.read_text(encoding="utf-8", errors="replace")
            anchor_cache[p] = extract_markdown_anchors(txt)
        return anchor_cache[p]

    links_checked = 0
    re_trg_code = re.compile(r"\b(TRG-\d{2})\b")
    re_trg_range = re.compile(r"`?TRG-(\d{2})`?\s*(?:\.\.|~|～|—)\s*`?TRG-(\d{2})`?")
    re_lm_def = re.compile(r"^(?:#{2,4}\s+.*?\b|\|\s*(?:\*\*|`)?)(LM-[A-Z0-9]+-\d+)\b")

    for md_path in md_files:
        rel_path = md_path.relative_to(eff_kb_root).as_posix()
        all_kb_rel_paths.add(rel_path)
        raw_text = md_path.read_text(encoding="utf-8", errors="replace")
        raw_texts_by_rel[rel_path] = raw_text
        line_count = len(raw_text.splitlines())

        # (a) Frontmatter schema & controlled vocabulary validation
        fm, body, fm_errs = parse_frontmatter(raw_text)
        for fe in fm_errs:
            errors.append({"check": "frontmatter", "file": rel_path, "detail": fe})

        if fm is not None:
            missing = [k for k in REQUIRED_FM_KEYS if k not in fm]
            if missing:
                errors.append(
                    {"check": "frontmatter", "file": rel_path, "detail": f"Missing required keys: {missing}"}
                )
            cid = str(fm.get("id") or "").strip()
            if not cid:
                errors.append({"check": "frontmatter", "file": rel_path, "detail": "Empty 'id'"})
            else:
                id_to_paths[cid].append(rel_path)

            layer = str(fm.get("layer") or "").strip()
            if layer not in VALID_LAYERS:
                errors.append(
                    {"check": "frontmatter", "file": rel_path, "detail": f"Invalid layer '{layer}' (expected {sorted(VALID_LAYERS)})"}
                )
            kind = str(fm.get("kind") or "").strip()
            if kind not in VALID_KINDS:
                errors.append(
                    {"check": "frontmatter", "file": rel_path, "detail": f"Invalid kind '{kind}' (expected {sorted(VALID_KINDS)})"}
                )
            for lk in FM_LIST_KEYS:
                if lk in fm and not isinstance(fm[lk], list):
                    errors.append(
                        {"check": "frontmatter", "file": rel_path, "detail": f"Field '{lk}' must be a YAML list"}
                    )
            if isinstance(fm.get("domains"), list) and valid_domains:
                bad_doms = [d for d in fm["domains"] if d not in valid_domains]
                if bad_doms:
                    errors.append(
                        {
                            "check": "invalid_domain",
                            "file": rel_path,
                            "detail": f"Invalid domains {bad_doms} (expected subset of {sorted(valid_domains)})",
                        }
                    )
            if isinstance(fm.get("triggers"), list):
                if valid_triggers:
                    bad_trgs = [t for t in fm["triggers"] if t not in valid_triggers]
                    if bad_trgs:
                        errors.append(
                            {
                                "check": "invalid_trigger",
                                "file": rel_path,
                                "detail": f"Invalid triggers {bad_trgs} (expected subset of {sorted(valid_triggers)})",
                            }
                        )
                else:
                    bad_fmt = [t for t in fm["triggers"] if not re.fullmatch(r"TRG-\d{2}", t)]
                    if bad_fmt:
                        errors.append(
                            {
                                "check": "invalid_trigger",
                                "file": rel_path,
                                "detail": f"Invalid trigger format {bad_fmt} (expected TRG-XX)",
                            }
                        )
            for sk in ("title", "evidence", "updated"):
                if sk in fm and not str(fm[sk]).strip():
                    errors.append(
                        {"check": "frontmatter", "file": rel_path, "detail": f"Empty required scalar '{sk}'"}
                    )

            # (a2) FM-vs-body trigger parity on 02-domains/*.md
            if rel_path.startswith("02-domains/") and not rel_path.endswith("README.md") and isinstance(fm.get("triggers"), list):
                fm_trgs = set(fm["triggers"])
                body_no_fence_lines: List[str] = []
                in_f = False
                for bl in body.splitlines():
                    if bl.lstrip().startswith(("```", "~~~")):
                        in_f = not in_f
                        continue
                    if not in_f:
                        body_no_fence_lines.append(bl)
                body_nf = "\n".join(body_no_fence_lines)
                body_trgs: Set[str] = set(re_trg_code.findall(body_nf))
                for rm in re_trg_range.finditer(body_nf):
                    lo, hi = int(rm.group(1)), int(rm.group(2))
                    if 1 <= lo <= hi <= 99:
                        for n in range(lo, hi + 1):
                            body_trgs.add(f"TRG-{n:02d}")
                relevant_body_trgs = (body_trgs & valid_triggers) if valid_triggers else body_trgs
                only_fm = sorted(fm_trgs - body_trgs)
                only_body = sorted(relevant_body_trgs - fm_trgs)
                if only_fm or only_body:
                    errors.append(
                        {
                            "check": "domain_trigger_parity",
                            "file": rel_path,
                            "detail": f"Domain FM/body trigger mismatch: only_in_fm={only_fm}, only_in_body={only_body}",
                        }
                    )

        # (b) Card size hygiene
        if line_count > eff_max_lines:
            item = {
                "check": "card_size",
                "file": rel_path,
                "lines": line_count,
                "detail": f"Card has {line_count} lines (limit {eff_max_lines})",
            }
            if strict_size or line_count > hard_size_cap:
                errors.append(item)
            else:
                warnings.append(item)

        # (b2) Markdown GFM table column-count check
        in_code_tbl = False
        in_tbl = False
        expected_cols: Optional[int] = None
        for t_lno, t_line in enumerate(raw_text.splitlines(), 1):
            ts = t_line.strip()
            if ts.startswith(("```", "~~~")):
                in_code_tbl = not in_code_tbl
                in_tbl = False
                expected_cols = None
                continue
            if in_code_tbl:
                continue
            if ts.startswith("|") and ts.endswith("|"):
                cols = len(re.findall(r"(?<!\\)\|", ts)) - 1
                if not in_tbl:
                    in_tbl = True
                    expected_cols = cols
                elif expected_cols is not None and cols != expected_cols:
                    errors.append(
                        {
                            "check": "table_pipe_mismatch",
                            "file": rel_path,
                            "line": t_lno,
                            "detail": f"Table row has {cols} columns, expected {expected_cols} (possible unescaped `|`)",
                        }
                    )
            else:
                in_tbl = False
                expected_cols = None

        # (b3) Landmine detail file checks: unique LM-* IDs + mandatory inline TRG-XX tag
        if rel_path.startswith("04-impact/landmines/") and not rel_path.endswith("README.md"):
            b_lines = body.splitlines()
            lm_positions: List[Tuple[int, str, bool]] = []
            for bi, bl in enumerate(b_lines):
                mlm = re_lm_def.match(bl.strip())
                if mlm:
                    lm_id = mlm.group(1).upper()
                    lm_id_locs[lm_id].append(f"{rel_path}:{bi + 1}")
                    lm_positions.append((bi, lm_id, bl.strip().startswith("|")))
            for pos_idx, (bi, lm_id, is_tbl_row) in enumerate(lm_positions):
                if is_tbl_row:
                    chunk_txt = b_lines[bi]
                else:
                    nxt_bi = lm_positions[pos_idx + 1][0] if pos_idx + 1 < len(lm_positions) else len(b_lines)
                    chunk_txt = "\n".join(b_lines[bi:nxt_bi])
                if not re_trg_code.search(chunk_txt):
                    errors.append(
                        {
                            "check": "missing_landmine_trigger",
                            "file": rel_path,
                            "line": bi + 1,
                            "detail": f"Landmine entry '{lm_id}' is missing an inline TRG-XX tag",
                        }
                    )

        # (c) & (d) Relative links, anchors, and forbidden targets
        for lineno, raw_target in extract_relative_links(raw_text):
            links_checked += 1
            decoded_target = urllib.parse.unquote(raw_target)
            path_part, anchor_part = (
                decoded_target.split("#", 1) if "#" in decoded_target else (decoded_target, "")
            )

            target_path = md_path if not path_part else (md_path.parent / path_part).resolve()
            try:
                rel_from_kb = os.path.relpath(str(target_path), str(eff_kb_root)).replace("\\", "/")
            except ValueError:
                rel_from_kb = decoded_target
            # Match forbidden patterns against raw link & KB-relative path (never arbitrary ancestor dirs like
            # macOS `/private/tmp`). For links escaping `eff_kb_root` (`../`), also check `lca.name/<rel>` for
            # multi-segment patterns like `docs/legacy/` or `docs/private/`.
            lca_prefixed = ""
            if rel_from_kb.startswith("../"):
                try:
                    lca = pathlib.Path(os.path.commonpath([str(eff_kb_root), str(target_path)]))
                    if lca.name:
                        lca_prefixed = f"{lca.name}/{target_path.relative_to(lca).as_posix()}"
                except ValueError:
                    lca_prefixed = ""

            def _hits_forbidden(fp: str) -> bool:
                if fp in decoded_target or fp in rel_from_kb:
                    return True
                if lca_prefixed and "/" in fp.strip("/") and fp in lca_prefixed:
                    return True
                return False

            if any(_hits_forbidden(fp) for fp in forbidden_patterns):
                errors.append(
                    {
                        "check": "forbidden_link",
                        "file": rel_path,
                        "line": lineno,
                        "target": raw_target,
                        "detail": f"Forbidden link target: {raw_target}",
                    }
                )
                continue

            if not target_path.exists():
                errors.append(
                    {
                        "check": "broken_link",
                        "file": rel_path,
                        "line": lineno,
                        "target": raw_target,
                        "detail": f"Target file does not exist: {raw_target}",
                    }
                )
                continue

            try:
                rel_target = target_path.relative_to(eff_kb_root).as_posix()
                if rel_target.endswith(".md"):
                    intra_kb_graph[rel_path].add(rel_target)
            except ValueError:
                pass

            if anchor_part and target_path.is_file() and target_path.suffix.lower() == ".md":
                anc_low = anchor_part.strip().lower()
                anc_collapsed = re.sub(r"-+", "-", anc_low).strip("-")
                valid_anchors = get_anchors(target_path)
                if anc_low not in valid_anchors and anc_collapsed not in valid_anchors:
                    errors.append(
                        {
                            "check": "broken_anchor",
                            "file": rel_path,
                            "line": lineno,
                            "target": raw_target,
                            "detail": f"Anchor '#{anchor_part}' not found in {path_part or rel_path}",
                        }
                    )

    # (e) Duplicate IDs (frontmatter + LM-*)
    for cid, paths in id_to_paths.items():
        if len(paths) > 1:
            errors.append(
                {
                    "check": "duplicate_id",
                    "id": cid,
                    "files": paths,
                    "detail": f"Duplicate frontmatter id '{cid}' in {paths}",
                }
            )
    for lm_id, locs in sorted(lm_id_locs.items()):
        if len(locs) > 1:
            errors.append(
                {
                    "check": "duplicate_landmine_id",
                    "id": lm_id,
                    "files": locs,
                    "detail": f"Duplicate landmine id '{lm_id}' at {locs}",
                }
            )

    # (e2) 100% LM-* indexing in 04-impact/landmines/README.md
    if "04-impact/landmines/README.md" in raw_texts_by_rel and lm_id_locs:
        lm_readme_txt = raw_texts_by_rel["04-impact/landmines/README.md"]
        missing_in_readme = sorted(lid for lid in lm_id_locs if lid not in lm_readme_txt)
        if missing_in_readme:
            errors.append(
                {
                    "check": "unindexed_landmine_id",
                    "file": "04-impact/landmines/README.md",
                    "detail": f"{len(missing_in_readme)} LM-* IDs missing from landmines/README.md: {missing_in_readme[:12]}",
                }
            )

    # (e3) 03-chains/README.md parity with 03-chains/track-*.md
    if "03-chains/README.md" in all_kb_rel_paths:
        chain_links = intra_kb_graph.get("03-chains/README.md", set())
        disk_tracks = sorted(
            p for p in all_kb_rel_paths if p.startswith("03-chains/track-") and p.endswith(".md")
        )
        missing_tracks = [t for t in disk_tracks if t not in chain_links]
        if missing_tracks:
            errors.append(
                {
                    "check": "unindexed_chain_card",
                    "file": "03-chains/README.md",
                    "detail": f"Chain track files not linked in 03-chains/README.md: {missing_tracks}",
                }
            )

    # (e4) Orphan reachability from INDEX.md
    if "INDEX.md" not in all_kb_rel_paths:
        errors.append(
            {
                "check": "orphan_root",
                "file": "INDEX.md",
                "detail": f"Entry file {eff_kb_root / 'INDEX.md'} does not exist",
            }
        )
    else:
        visited: Set[str] = {"INDEX.md"}
        queue: collections.deque[str] = collections.deque(["INDEX.md"])
        while queue:
            cur = queue.popleft()
            for nxt in intra_kb_graph.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        orphans = sorted(all_kb_rel_paths - visited)
        for orph in orphans:
            errors.append(
                {
                    "check": "orphan_card",
                    "file": orph,
                    "detail": f"Card '{orph}' is unreachable from INDEX.md",
                }
            )

    # (e5) Structured E1 runtime JSON schema & sanitization check (when present)
    e1_rel_str = cfg.e1_runtime_file or DEFAULT_E1_RUNTIME_FILE
    e1_json_path = pathlib.Path(e1_rel_str)
    if not e1_json_path.is_absolute():
        e1_json_path = eff_kb_root / e1_json_path
    e1_disk_tuples: Optional[Set[Tuple[str, ...]]] = None
    if e1_json_path.exists():
        e1_disk_tuples = set()
        e1_seen_ids: Set[str] = set()
        e1_raw_text = ""
        try:
            e1_raw_text = e1_json_path.read_text(encoding="utf-8")
            e1_doc = json.loads(e1_raw_text)
            if RE_E1_SENSITIVE.search(e1_raw_text) or _e1_doc_has_sensitive(e1_doc):
                errors.append(
                    {
                        "check": "e1_runtime_sensitive",
                        "file": e1_rel_str,
                        "detail": f"Sensitive pattern (private IP / secret / local path) detected in {e1_rel_str}",
                    }
                )
            if not isinstance(e1_doc, dict) or e1_doc.get("schema_version") != 1 or not isinstance(e1_doc.get("items"), list):
                errors.append(
                    {
                        "check": "e1_runtime_schema",
                        "file": e1_rel_str,
                        "detail": "e1-runtime.json must be a JSON object with schema_version=1 and list 'items'",
                    }
                )
            else:
                for idx_i, it in enumerate(e1_doc["items"]):
                    if not isinstance(it, dict):
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item #{idx_i} is not a JSON object",
                            }
                        )
                        continue
                    eid = str(it.get("id") or "").strip()
                    rtype = str(it.get("resource_type") or "").strip().lower()
                    name = str(it.get("name") or "").strip()
                    status = str(it.get("status") or "").strip().upper()
                    evidence = str(it.get("evidence") or "").strip()
                    raw_triggers = it.get("triggers")
                    raw_aliases = it.get("match_aliases")
                    if raw_triggers is not None and not isinstance(raw_triggers, list):
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item '{eid or idx_i}' field 'triggers' must be a JSON list",
                            }
                        )
                    if raw_aliases is not None and not isinstance(raw_aliases, list):
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item '{eid or idx_i}' field 'match_aliases' must be a JSON list",
                            }
                        )
                    if isinstance(raw_triggers, list):
                        trgs_norm = [str(x).strip().upper() for x in raw_triggers if str(x).strip()]
                    elif isinstance(raw_triggers, str) and raw_triggers.strip():
                        trgs_norm = [raw_triggers.strip().upper()]
                    else:
                        trgs_norm = []
                    if isinstance(raw_aliases, list):
                        aliases_norm = [str(x).strip() for x in raw_aliases if str(x).strip()]
                    elif isinstance(raw_aliases, str) and raw_aliases.strip():
                        aliases_norm = [raw_aliases.strip()]
                    else:
                        aliases_norm = []
                    if not eid or not name or not evidence:
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item #{idx_i} missing required field (id/name/evidence)",
                            }
                        )
                    elif eid in e1_seen_ids:
                        errors.append(
                            {
                                "check": "e1_runtime_duplicate_id",
                                "file": e1_rel_str,
                                "detail": f"Duplicate E1 item id '{eid}'",
                            }
                        )
                    else:
                        e1_seen_ids.add(eid)
                        e1_disk_tuples.add(
                            (
                                eid,
                                rtype,
                                name,
                                status,
                                str(it.get("repo") or "").strip(),
                                str(it.get("cluster") or "").strip(),
                                json.dumps(trgs_norm, ensure_ascii=False),
                                str(it.get("observed_at") or e1_doc.get("observed_at") or "").strip(),
                                evidence,
                                str(it.get("action_hint") or "").strip(),
                                json.dumps(aliases_norm, ensure_ascii=False),
                            )
                        )
                    if rtype not in VALID_E1_RESOURCE_TYPES:
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item '{eid or idx_i}' has invalid resource_type '{rtype}'",
                            }
                        )
                    if status not in VALID_E1_STATUSES:
                        errors.append(
                            {
                                "check": "e1_runtime_schema",
                                "file": e1_rel_str,
                                "detail": f"Item '{eid or idx_i}' has invalid status '{status}'",
                            }
                        )
                    if cfg.triggers and isinstance(raw_triggers, list):
                        for trg in trgs_norm:
                            if trg not in cfg.triggers:
                                errors.append(
                                    {
                                        "check": "e1_runtime_schema",
                                        "file": e1_rel_str,
                                        "detail": f"Item '{eid or idx_i}' has invalid trigger '{trg}'",
                                    }
                                )
        except Exception as exc:
            if e1_raw_text and RE_E1_SENSITIVE.search(e1_raw_text):
                errors.append(
                    {
                        "check": "e1_runtime_sensitive",
                        "file": e1_rel_str,
                        "detail": f"Sensitive pattern (private IP / secret / local path) detected in {e1_rel_str}",
                    }
                )
            errors.append(
                {
                    "check": "e1_runtime_schema",
                    "file": e1_rel_str,
                    "detail": f"Failed to parse {e1_rel_str}: {exc}",
                }
            )

    # (f) ProofCore SQLite check + kb_cards parity + WRONGTYPE lock documentation check
    db_path = cfg.out_dir / "index.sqlite"
    pc_counts: Dict[str, int] = {}
    if cards_only:
        pass
    elif not db_path.exists():
        errors.append(
            {
                "check": "proofcore_sqlite",
                "file": str(db_path),
                "detail": "ProofCore SQLite database does not exist (run build_proofcore.py first, or pass --cards-only for docs-only CI)",
            }
        )
    else:
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            existing_tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for tbl in ("repos", "table_refs", "locks", "entrypoints", "enums_constants", "comment_signals", "e1_runtime", "call_edges", "kb_cards"):
                if tbl not in existing_tables:
                    pc_counts[tbl] = 0
                    if (tbl not in ("call_edges", "comment_signals", "e1_runtime")) or tbl in require_nonempty:
                        errors.append(
                            {
                                "check": "proofcore_sqlite",
                                "table": tbl,
                                "detail": f"ProofCore table '{tbl}' is missing",
                            }
                        )
                    continue
                cnt = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                pc_counts[tbl] = cnt
                if cnt == 0:
                    entry = {
                        "check": "proofcore_sqlite",
                        "table": tbl,
                        "detail": f"ProofCore table '{tbl}' is empty (count=0)",
                    }
                    if tbl in require_nonempty:
                        errors.append(entry)
                    elif tbl in ("repos", "table_refs", "locks", "entrypoints", "enums_constants"):
                        warnings.append(entry)

            if e1_disk_tuples is not None:
                if "e1_runtime" not in existing_tables:
                    errors.append(
                        {
                            "check": "proofcore_e1_sync",
                            "file": str(db_path),
                            "detail": f"{e1_rel_str} exists on disk but SQLite table 'e1_runtime' is missing (run `build_proofcore.py --cards-only`)",
                        }
                    )
                else:
                    db_e1_tuples = {
                        tuple(str(r[c] or "") for c in range(11))
                        for r in conn.execute(
                            "SELECT id, resource_type, name, status, repo, cluster, triggers_json, observed_at, evidence, action_hint, match_aliases_json FROM e1_runtime"
                        ).fetchall()
                    }
                    if db_e1_tuples != e1_disk_tuples:
                        diff_ids = sorted({t[0] for t in (e1_disk_tuples ^ db_e1_tuples)})
                        errors.append(
                            {
                                "check": "proofcore_e1_sync",
                                "file": str(db_path),
                                "detail": f"SQLite e1_runtime content out of sync with {e1_rel_str} (run `build_proofcore.py --cards-only`): changed_ids={diff_ids[:8]}",
                            }
                        )

            if "kb_cards" in existing_tables:
                db_card_paths = {r[0] for r in conn.execute("SELECT path FROM kb_cards").fetchall()}
                if db_card_paths != all_kb_rel_paths:
                    missing_in_db = sorted(all_kb_rel_paths - db_card_paths)
                    extra_in_db = sorted(db_card_paths - all_kb_rel_paths)
                    errors.append(
                        {
                            "check": "proofcore_kb_sync",
                            "file": str(db_path),
                            "detail": f"SQLite kb_cards out of sync with disk (run `build_proofcore.py --cards-only`): missing_in_db={missing_in_db[:6]}, extra_in_db={extra_in_db[:6]}",
                        }
                    )

            if "04-impact/shared-resources-locks.md" in raw_texts_by_rel and "locks" in existing_tables:
                srl_low = raw_texts_by_rel["04-impact/shared-resources-locks.md"].lower()
                srl_nound = srl_low.replace("_", "")
                all_redis_locks = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT repo, file_path, line_no, lock_key, lock_protocol FROM locks WHERE lock_protocol != 'db_for_update'"
                    ).fetchall()
                ]
                for wt in detect_wrongtype_risks(all_redis_locks):
                    nk = wt["normalized_key"]
                    documented = (nk in srl_low) or (nk.replace("_", "") in srl_nound)
                    if not documented and "_" in nk:
                        pref, suf = nk.split("_", 1)
                        if len(pref) >= 6 and f"{pref}_" in srl_low and suf in srl_low:
                            documented = True
                    if not documented:
                        errors.append(
                            {
                                "check": "undocumented_wrongtype_lock",
                                "file": "04-impact/shared-resources-locks.md",
                                "detail": f"ProofCore live WRONGTYPE lock '{nk}' ({wt['protocols']} across {wt['repos']}) is not documented in shared-resources-locks.md",
                            }
                        )
            conn.close()
        except Exception as exc:
            errors.append(
                {
                    "check": "proofcore_sqlite",
                    "file": str(db_path),
                    "detail": f"Failed reading SQLite database: {exc}",
                }
            )

    return {
        "passed": len(errors) == 0,
        "summary": {
            "markdown_files": len(md_files),
            "links_checked": links_checked,
            "errors": len(errors),
            "warnings": len(warnings),
            "proofcore_counts": pc_counts,
        },
        "errors": errors,
        "warnings": warnings,
    }


def format_validate_md(rep: Dict[str, Any]) -> str:
    s = rep["summary"]
    status = "PASS" if rep["passed"] else "FAIL"
    lines: List[str] = [
        f"# KB Quality Gate Validation: **{status}**",
        f"- Markdown cards: **{s['markdown_files']}** | Links checked: **{s['links_checked']}** | "
        f"Errors: **{s['errors']}** | Warnings: **{s['warnings']}**",
    ]
    if s["proofcore_counts"]:
        pc_str = ", ".join(f"{k}={v}" for k, v in s["proofcore_counts"].items())
        lines.append(f"- ProofCore SQLite: {pc_str}")
    lines.append("")

    if rep["errors"]:
        lines.append("## Errors")
        for err in rep["errors"]:
            loc = err.get("file") or err.get("table") or err.get("id") or ""
            ln = f":{err['line']}" if err.get("line") else ""
            lines.append(f"- `[{err['check']}]` `{loc}{ln}` — {err['detail']}")
        lines.append("")

    if rep["warnings"]:
        lines.append("## Warnings")
        for w in rep["warnings"]:
            loc = w.get("file") or w.get("table") or ""
            lines.append(f"- `[{w['check']}]` `{loc}` — {w['detail']}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _compute_rel_posix(target_dir: pathlib.Path, code_root: pathlib.Path) -> str:
    try:
        rel = os.path.relpath(str(code_root.expanduser().resolve()), str(target_dir.expanduser().resolve()))
        return rel.replace("\\", "/")
    except ValueError:
        return code_root.expanduser().resolve().as_posix()


def run_init(
    target: pathlib.Path,
    code_root: Optional[pathlib.Path] = None,
    project_name: Optional[str] = None,
    with_skill: Optional[pathlib.Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Bootstrap a new ProofKB directory from `../templates/`, generate `kb.config.json`,
    and optionally install the agent skill under `<workspace_root>/.agents/skills/project-kb/SKILL.md`.
    """
    pkg_root = pathlib.Path(__file__).resolve().parent.parent
    templates_dir = pkg_root / "templates"
    skill_src = pkg_root / "agent-kit" / "SKILL.md"
    target_dir = target.expanduser().resolve()

    if not templates_dir.is_dir():
        raise FileNotFoundError(
            f"Templates directory not found at {templates_dir}. Ensure ProofKB's `templates/` directory is present."
        )

    if target_dir.exists() and any(target_dir.iterdir()) and not force:
        raise FileExistsError(
            f"Target directory `{target_dir}` already exists and is not empty. Pass `--force` to overwrite."
        )

    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(str(templates_dir), str(target_dir), dirs_exist_ok=True)

    eff_name = (project_name or "MyProject").strip() or "MyProject"
    example_cfg = target_dir / "kb.config.example.json"
    final_cfg = target_dir / "kb.config.json"

    if example_cfg.is_file():
        cfg_data = json.loads(example_cfg.read_text(encoding="utf-8"))
        example_cfg.unlink()
    elif final_cfg.is_file():
        cfg_data = json.loads(final_cfg.read_text(encoding="utf-8"))
    else:
        cfg_data = {
            "project_name": eff_name,
            "kb_root": ".",
            "code_root": "../repos",
            "out_dir": "_proofcore",
            "active_since": "2024-01-01",
            "max_card_lines": 260,
            "domains": [],
            "core_tables": [],
            "java_package_prefixes": [],
            "fe_api_prefixes": list(DEFAULT_FE_API_PREFIXES),
            "service_repo_map": {},
            "url_hint_repo_map": {},
            "frontend_isolation_prefixes": [],
            "uncloned_known_gaps": [],
            "forbidden_link_patterns": list(DEFAULT_FORBIDDEN_LINK_PATTERNS),
            "require_nonempty_tables": list(DEFAULT_REQUIRE_NONEMPTY_TABLES),
            "triggers": {},
            "capability_known_gaps": [],
        }

    cfg_data["project_name"] = eff_name
    if code_root is not None:
        cfg_data["code_root"] = _compute_rel_posix(target_dir, code_root)

    final_cfg.write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Replace optional {{PROJECT_NAME}} placeholder in copied Markdown templates
    for md_file in target_dir.rglob("*.md"):
        try:
            txt = md_file.read_text(encoding="utf-8")
            if "{{PROJECT_NAME}}" in txt:
                md_file.write_text(txt.replace("{{PROJECT_NAME}}", eff_name), encoding="utf-8")
        except OSError:
            pass

    engine_dir = pathlib.Path(__file__).resolve().parent
    skill_installed_path: Optional[pathlib.Path] = None
    if with_skill is not None:
        if not skill_src.is_file():
            raise FileNotFoundError(
                f"Agent skill template not found at {skill_src}. Ensure `agent-kit/SKILL.md` is present."
            )
        ws_root = with_skill.expanduser().resolve()
        skill_dst = ws_root / ".agents" / "skills" / "project-kb" / "SKILL.md"
        if skill_dst.exists() and not force:
            raise FileExistsError(
                f"Skill file `{skill_dst}` already exists. Pass `--force` to overwrite."
            )
        skill_dst.parent.mkdir(parents=True, exist_ok=True)
        kb_rel_ws = _compute_rel_posix(ws_root, target_dir)
        engine_rel_ws = _compute_rel_posix(ws_root, engine_dir)
        skill_txt = skill_src.read_text(encoding="utf-8")
        skill_txt = (
            skill_txt.replace("{{PROJECT_NAME}}", eff_name)
            .replace("<KB_ROOT>", kb_rel_ws)
            .replace("<ENGINE_DIR>", engine_rel_ws)
        )
        skill_dst.write_text(skill_txt, encoding="utf-8")
        skill_installed_path = skill_dst

    resolved_code_root = (target_dir / cfg_data.get("code_root", "../repos")).resolve()
    return {
        "project_name": eff_name,
        "target": str(target_dir),
        "config_path": str(final_cfg),
        "code_root": cfg_data.get("code_root", "../repos"),
        "code_root_exists": resolved_code_root.exists(),
        "skill_path": str(skill_installed_path) if skill_installed_path else None,
        "next_steps": [
            f'python "{engine_dir / "build_proofcore.py"}" --config "{final_cfg}"',
            f'python "{engine_dir / "kb.py"}" --config "{final_cfg}" validate --strict-size',
            f'python "{engine_dir / "kb.py"}" --config "{final_cfg}" prd-check "your requirement summary"',
            f'python "{engine_dir / "kb.py"}" --config "{final_cfg}" freshness --strict',
        ],
    }


def format_init_md(res: Dict[str, Any]) -> str:
    lines: List[str] = [
        f"# Initialized ProofKB for `{res['project_name']}`",
        f"- **KB target**: `{res['target']}`",
        f"- **Config file**: `{res['config_path']}` (`code_root`: `{res['code_root']}`)",
    ]
    if not res.get("code_root_exists", True):
        lines.append(
            f"- ⚠️ **Note**: resolved `code_root` (`{res['code_root']}`) does not exist yet — "
            "update `code_root` in `kb.config.json` (or pass `--code-root <path>`) before building ProofCore."
        )
    if res.get("skill_path"):
        lines.append(f"- **Agent skill installed**: `{res['skill_path']}`")
    lines.append("")
    lines.append("## Next Steps")
    lines.append("1. Verify `code_root` and customize domains, triggers, and core tables in `kb.config.json`.")
    lines.append("2. Build the deterministic ProofCore index (add `--scan-working-tree` for non-git folders):")
    lines.append(f"   `{res['next_steps'][0]}`")
    lines.append("3. Run the deterministic KB quality gate:")
    lines.append(f"   `{res['next_steps'][1]}`")
    lines.append("4. Run your first PRD impact & landmine check:")
    lines.append(f"   `{res['next_steps'][2]}`")
    lines.append("5. Verify repo@sha card pin freshness:")
    lines.append(f"   `{res['next_steps'][3]}`")
    return "\n".join(lines).strip() + "\n"


def _add_shared_config_args(p: argparse.ArgumentParser, suppress_defaults: bool = False) -> None:
    dflt = argparse.SUPPRESS if suppress_defaults else None
    p.add_argument("--config", type=pathlib.Path, default=dflt, help="Path to kb.config.json.")
    p.add_argument("--kb-root", type=pathlib.Path, default=dflt, help="Path to KB root directory.")
    p.add_argument("--code-root", type=pathlib.Path, default=dflt, help="Path to source repositories root.")
    p.add_argument("--out-dir", type=pathlib.Path, default=dflt, help="Path to ProofCore output directory.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kb.py",
        description="ProofKB Progressive Exploration, Reverse Blast-Radius, PRD Check & Quality Gate CLI.",
    )
    _add_shared_config_args(parser, suppress_defaults=False)

    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Scaffold a new ProofKB knowledge base from templates.")
    p_init.add_argument("--target", type=pathlib.Path, required=True, help="Destination KB directory.")
    p_init.add_argument("--code-root", type=pathlib.Path, default=argparse.SUPPRESS, help="Source repos directory.")
    p_init.add_argument("--name", default="MyProject", help="Project name stored in kb.config.json.")
    p_init.add_argument("--with-skill", type=pathlib.Path, default=None, help="Workspace root where .agents/skills/project-kb/SKILL.md will be installed.")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing target files.")
    p_init.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    # explore
    p_exp = sub.add_parser("explore", help="Progressively explore L1/L2/L3 KB cards + live ProofCore facts.")
    _add_shared_config_args(p_exp, suppress_defaults=True)
    p_exp.add_argument("query", help="Requirement phrase, term, table, or trigger.")
    p_exp.add_argument("--depth", choices=("l1", "l2", "l3", "all"), default="all", help="Exploration depth.")
    p_exp.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    # impact
    p_imp = sub.add_parser("impact", help="Reverse blast-radius report for table/lock/trigger/repo/endpoint/enum.")
    _add_shared_config_args(p_imp, suppress_defaults=True)
    p_imp.add_argument("--table", help="SQL table name (e.g., orders or billing.invoices).")
    p_imp.add_argument("--lock", help="Redis/DB lock key or prefix.")
    p_imp.add_argument("--trigger", help="Change trigger ID (e.g., TRG-01).")
    p_imp.add_argument("--repo", help="Repository name (short or full).")
    p_imp.add_argument("--endpoint", help="HTTP endpoint, job name, or frontend API path.")
    p_imp.add_argument("--enum", help="Enum/constant group name or symbol.")
    p_imp.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    # prd-check
    p_prd = sub.add_parser("prd-check", help="Generate a 6-section Requirement Impact & Anti-Omission Alignment Card.")
    _add_shared_config_args(p_prd, suppress_defaults=True)
    p_prd.add_argument("requirement", help="Product idea or PRD summary.")
    p_prd.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    # freshness
    p_fr = sub.add_parser("freshness", help="Verify KB card repo@sha pins against ProofCore baseline.")
    _add_shared_config_args(p_fr, suppress_defaults=True)
    p_fr.add_argument("--strict", action="store_true", help="Exit 1 if any pin is stale or unknown.")
    p_fr.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    # validate
    p_val = sub.add_parser("validate", help="Run deterministic KB schema, size, link, anchor, orphan & ProofCore gates.")
    _add_shared_config_args(p_val, suppress_defaults=True)
    p_val.add_argument("--max-lines", type=int, default=None, help="Card line-count hygiene threshold (defaults to config max_card_lines).")
    p_val.add_argument("--strict-size", action="store_true", help="Fail gate on any card exceeding max-lines.")
    p_val.add_argument("--cards-only", action="store_true", help="Validate Markdown cards/links/schema/orphans only without requiring a ProofCore SQLite index (useful for docs-only PR CI).")
    p_val.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        res = run_init(
            target=args.target,
            code_root=getattr(args, "code_root", None),
            project_name=args.name,
            with_skill=args.with_skill,
            force=args.force,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_init_md(res), end="")
        return 0

    cfg = load_config(
        config_path=getattr(args, "config", None),
        kb_root=getattr(args, "kb_root", None),
        code_root=getattr(args, "code_root", None),
        out_dir=getattr(args, "out_dir", None),
    )

    if args.command == "explore":
        res = run_explore(query=args.query, depth=args.depth, config=cfg)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_explore_md(res), end="")
        return 0

    if args.command == "impact":
        if not any((args.table, args.lock, args.trigger, args.repo, args.endpoint, args.enum)):
            parser.error("impact requires at least one of --table, --lock, --trigger, --repo, --endpoint, --enum")
        res = run_impact(
            table=args.table,
            lock=args.lock,
            trigger=args.trigger,
            repo=args.repo,
            endpoint=args.endpoint,
            enum=args.enum,
            config=cfg,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_impact_md(res), end="")
        return 0

    if args.command == "prd-check":
        res = run_prd_check(requirement=args.requirement, config=cfg)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_prd_check_md(res), end="")
        return 0

    if args.command == "freshness":
        res = run_freshness(config=cfg)
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_freshness_md(res), end="")
        if args.strict and (
            res["summary"]["pins_stale"] > 0 or res["summary"]["pins_unknown_repo"] > 0
        ):
            return 1
        return 0

    if args.command == "validate":
        res = run_validate(
            max_lines=args.max_lines,
            strict_size=args.strict_size,
            cards_only=args.cards_only,
            config=cfg,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_validate_md(res), end="")
        return 0 if res["passed"] else 1

    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        raise SystemExit(0)
