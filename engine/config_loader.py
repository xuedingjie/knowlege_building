#!/usr/bin/env python3
"""
Configuration loader for ProofKB (`kb.config.json`).

Discovery precedence:
  1. Explicit `--config <path>`
  2. `<kb_root>/kb.config.json`
  3. Built-in minimal generic defaults (zero config file required)

Pure Python 3 standard library only.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

DEFAULT_PROJECT_NAME = "MyProject"
DEFAULT_ACTIVE_SINCE = "2024-01-01"
DEFAULT_MAX_CARD_LINES = 260
DEFAULT_FE_API_PREFIXES: Tuple[str, ...] = (
    "/api/",
    "/admin-api/",
    "/app-api/",
    "/v1/",
    "/v2/",
)
DEFAULT_FORBIDDEN_LINK_PATTERNS: Tuple[str, ...] = (
    "private/",
    "docs/private/",
)
DEFAULT_REQUIRE_NONEMPTY_TABLES: Tuple[str, ...] = ("repos",)
DEFAULT_BRANCH_NAMES: Tuple[str, ...] = ("master", "main")
DEFAULT_E1_RUNTIME_FILE = "04-impact/e1-runtime.json"
VALID_E1_RESOURCE_TYPES: Set[str] = {"table", "job", "switch", "endpoint", "service", "infra"}
VALID_E1_STATUSES: Set[str] = {
    "RUNNING",
    "ACTIVE",
    "STOPPED",
    "DORMANT",
    "NOT_CONFIGURED",
    "RISK_ON",
    "FALSE_NEGATIVE_WARN",
    "UNCLONED_GAP",
    "NEEDS_E1_CHECK",
}


def _as_str_list(val: Any, default: Sequence[str] = ()) -> List[str]:
    if val is None:
        return list(default)
    if isinstance(val, (list, tuple, set)):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return list(default)


def _as_str_dict(val: Any, lower_keys: bool = False) -> Dict[str, str]:
    if not isinstance(val, dict):
        return {}
    out: Dict[str, str] = {}
    for k, v in val.items():
        ks = str(k).strip()
        vs = str(v).strip()
        if ks and vs:
            out[ks.lower() if lower_keys else ks] = vs
    return out


def _normalize_triggers(raw: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for raw_id, info in raw.items():
        trg_id = str(raw_id).strip().upper()
        if not trg_id:
            continue
        if not isinstance(info, dict):
            info = {"title": str(info).strip()}
        out[trg_id] = {
            "title": str(info.get("title") or trg_id).strip(),
            "domains": _as_str_list(info.get("domains")),
            "tables": [t.lower() for t in _as_str_list(info.get("tables"))],
            "locks": _as_str_list(info.get("locks")),
            "entry_hints": _as_str_list(info.get("entry_hints")),
            "aliases": _as_str_list(info.get("aliases")),
        }
    return out


def _normalize_uncloned_gaps(raw: Any) -> List[Dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        repo = str(item.get("repo") or "").strip()
        if not repo:
            continue
        out.append(
            {
                "repo": repo,
                "rel_path": str(item.get("rel_path") or f"uncloned/{repo}").strip(),
                "category": str(item.get("category") or "backend").strip(),
                "lang": str(item.get("lang") or "other").strip(),
                "note": str(item.get("note") or "").strip(),
            }
        )
    return out


def _normalize_capability_gaps(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        gid = str(item.get("id") or f"gap-{idx + 1}").strip()
        title = str(item.get("title") or gid).strip()
        out.append(
            {
                "id": gid,
                "title": title,
                "detail": str(item.get("detail") or "").strip(),
                "tables": [t.lower() for t in _as_str_list(item.get("tables"))],
                "entry_hints": _as_str_list(item.get("entry_hints")),
                "triggers": [t.upper() for t in _as_str_list(item.get("triggers"))],
                "aliases": _as_str_list(item.get("aliases")),
                "match_on_triggers": bool(item.get("match_on_triggers", False)),
            }
        )
    return out


def _resolve_rel_path(base_dir: pathlib.Path, raw_path: str) -> pathlib.Path:
    p = pathlib.Path(raw_path)
    if p.is_absolute():
        return p.resolve()
    return (base_dir / p).resolve()


def _quick_parse_domains_from_frontmatter(md_text: str) -> List[str]:
    """Lightweight frontmatter `domains` extractor used for zero-config domain inference."""
    lines = md_text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return []

    domains: List[str] = []
    in_domains_block = False
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if in_domains_block:
            if stripped.startswith("- "):
                val = stripped[2:].strip().strip("\"'")
                if val:
                    domains.append(val)
                continue
            in_domains_block = False
        if ":" in raw_line:
            key, rest = raw_line.split(":", 1)
            if key.strip() == "domains":
                val_str = rest.split("#", 1)[0].strip()
                if val_str == "":
                    in_domains_block = True
                elif val_str.startswith("[") and val_str.endswith("]"):
                    inner = val_str[1:-1].strip()
                    if inner:
                        for part in inner.split(","):
                            tok = part.strip().strip("\"'")
                            if tok:
                                domains.append(tok)
                else:
                    tok = val_str.strip("\"'")
                    if tok:
                        domains.append(tok)
    return domains


def infer_domains_from_kb(kb_root: pathlib.Path) -> List[str]:
    """
    Infer valid domain slugs from `<kb_root>/02-domains/*.md` file stems
    and the `domains` list inside their YAML frontmatter.
    """
    domains_dir = kb_root / "02-domains"
    if not domains_dir.is_dir():
        return []
    found: List[str] = []
    seen: Set[str] = set()
    for md_file in sorted(domains_dir.glob("*.md"), key=lambda p: p.name.lower()):
        if md_file.name.lower() == "readme.md":
            continue
        stem = md_file.stem.strip()
        if stem and stem not in seen:
            seen.add(stem)
            found.append(stem)
        try:
            text = md_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for dom in _quick_parse_domains_from_frontmatter(text):
            if dom and dom not in seen:
                seen.add(dom)
                found.append(dom)
    return found


@dataclasses.dataclass
class KBConfig:
    project_name: str = DEFAULT_PROJECT_NAME
    kb_root: pathlib.Path = dataclasses.field(default_factory=lambda: pathlib.Path.cwd().resolve())
    code_root: pathlib.Path = dataclasses.field(
        default_factory=lambda: (pathlib.Path.cwd() / "../repos").resolve()
    )
    out_dir: pathlib.Path = dataclasses.field(
        default_factory=lambda: (pathlib.Path.cwd() / "_proofcore").resolve()
    )
    active_since: str = DEFAULT_ACTIVE_SINCE
    default_branches: List[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_BRANCH_NAMES))
    max_card_lines: int = DEFAULT_MAX_CARD_LINES
    domains: List[str] = dataclasses.field(default_factory=list)
    core_tables: List[str] = dataclasses.field(default_factory=list)
    preserve_schema_prefixes: List[str] = dataclasses.field(default_factory=list)
    java_package_prefixes: List[str] = dataclasses.field(default_factory=list)
    fe_api_prefixes: List[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_FE_API_PREFIXES))
    service_repo_map: Dict[str, str] = dataclasses.field(default_factory=dict)
    url_hint_repo_map: Dict[str, str] = dataclasses.field(default_factory=dict)
    frontend_isolation_prefixes: List[str] = dataclasses.field(default_factory=list)
    uncloned_known_gaps: List[Dict[str, str]] = dataclasses.field(default_factory=list)
    forbidden_link_patterns: List[str] = dataclasses.field(
        default_factory=lambda: list(DEFAULT_FORBIDDEN_LINK_PATTERNS)
    )
    require_nonempty_tables: List[str] = dataclasses.field(
        default_factory=lambda: list(DEFAULT_REQUIRE_NONEMPTY_TABLES)
    )
    triggers: Dict[str, Dict[str, Any]] = dataclasses.field(default_factory=dict)
    capability_known_gaps: List[Dict[str, Any]] = dataclasses.field(default_factory=list)
    e1_runtime_file: str = DEFAULT_E1_RUNTIME_FILE
    config_path: Optional[pathlib.Path] = None

    def to_scan_options(self, scan_working_tree: bool = False, parser_engine: str = "regex-fallback") -> Dict[str, Any]:
        """Return a plain, picklable dict of scanner options for worker processes."""
        return {
            "core_tables": list(self.core_tables),
            "preserve_schema_prefixes": list(self.preserve_schema_prefixes),
            "java_package_prefixes": list(self.java_package_prefixes),
            "fe_api_prefixes": list(self.fe_api_prefixes),
            "service_repo_map": dict(self.service_repo_map),
            "url_hint_repo_map": dict(self.url_hint_repo_map),
            "frontend_isolation_prefixes": list(self.frontend_isolation_prefixes),
            "uncloned_known_gaps": [dict(g) for g in self.uncloned_known_gaps],
            "default_branches": list(self.default_branches),
            "scan_working_tree": bool(scan_working_tree),
            "parser_engine": str(parser_engine),
        }


def resolve_valid_domains(
    cfg: KBConfig,
    kb_root: Optional[pathlib.Path] = None,
) -> Set[str]:
    """
    Return the authoritative set of valid domain slugs:
      - If `cfg.domains` is non-empty, use it directly.
      - Otherwise infer from `<kb_root>/02-domains/*.md` stems + frontmatter
        and any domain referenced by configured triggers.
    """
    if cfg.domains:
        return set(cfg.domains)
    root = (kb_root or cfg.kb_root).resolve()
    inferred = set(infer_domains_from_kb(root))
    for info in cfg.triggers.values():
        for dom in info.get("domains", []):
            if dom:
                inferred.add(dom)
    return inferred


def _discover_config_file(
    config_path: Optional[pathlib.Path],
    kb_root: Optional[pathlib.Path],
) -> Optional[pathlib.Path]:
    if config_path is not None:
        resolved = config_path.expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Config file not found: {resolved}")
        return resolved

    if kb_root is not None:
        cand = kb_root.expanduser().resolve() / "kb.config.json"
        if cand.is_file():
            return cand
        return None

    cwd_cand = pathlib.Path.cwd().resolve() / "kb.config.json"
    if cwd_cand.is_file():
        return cwd_cand

    parent_cand = pathlib.Path(__file__).resolve().parent.parent / "kb.config.json"
    if parent_cand.is_file():
        return parent_cand

    return None


def load_config(
    config_path: Optional[pathlib.Path] = None,
    kb_root: Optional[pathlib.Path] = None,
    code_root: Optional[pathlib.Path] = None,
    out_dir: Optional[pathlib.Path] = None,
) -> KBConfig:
    """
    Load `kb.config.json` following the discovery order:
      1. Explicit `config_path`
      2. `<kb_root>/kb.config.json` (or CWD / engine parent `kb.config.json`)
      3. Built-in minimal generic defaults

    Explicit CLI overrides (`kb_root`, `code_root`, `out_dir`) take precedence over JSON fields.
    """
    found_cfg = _discover_config_file(config_path, kb_root)
    raw: Dict[str, Any] = {}
    if found_cfg is not None:
        raw_text = found_cfg.read_text(encoding="utf-8")
        loaded = json.loads(raw_text)
        if not isinstance(loaded, dict):
            raise ValueError(f"Config file must contain a JSON object: {found_cfg}")
        raw = loaded
        cfg_dir = found_cfg.parent
    else:
        cfg_dir = kb_root.expanduser().resolve() if kb_root is not None else pathlib.Path.cwd().resolve()

    if kb_root is not None:
        resolved_kb_root = kb_root.expanduser().resolve()
    else:
        resolved_kb_root = _resolve_rel_path(cfg_dir, str(raw.get("kb_root") or "."))

    if code_root is not None:
        resolved_code_root = code_root.expanduser().resolve()
    else:
        resolved_code_root = _resolve_rel_path(cfg_dir, str(raw.get("code_root") or "../repos"))

    if out_dir is not None:
        resolved_out_dir = out_dir.expanduser().resolve()
    else:
        resolved_out_dir = _resolve_rel_path(resolved_kb_root, str(raw.get("out_dir") or "_proofcore"))

    raw_max_lines = raw.get("max_card_lines", DEFAULT_MAX_CARD_LINES)
    try:
        max_card_lines = max(50, int(raw_max_lines))
    except (TypeError, ValueError):
        max_card_lines = DEFAULT_MAX_CARD_LINES

    active_since = str(raw.get("active_since") or DEFAULT_ACTIVE_SINCE).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", active_since):
        active_since = DEFAULT_ACTIVE_SINCE

    fe_prefixes = _as_str_list(raw.get("fe_api_prefixes"), default=DEFAULT_FE_API_PREFIXES)
    forbidden_links = (
        _as_str_list(raw.get("forbidden_link_patterns"))
        if "forbidden_link_patterns" in raw
        else list(DEFAULT_FORBIDDEN_LINK_PATTERNS)
    )
    require_nonempty = (
        _as_str_list(raw.get("require_nonempty_tables"))
        if "require_nonempty_tables" in raw
        else list(DEFAULT_REQUIRE_NONEMPTY_TABLES)
    )
    default_branches = (
        _as_str_list(raw.get("default_branches"))
        if "default_branches" in raw
        else list(DEFAULT_BRANCH_NAMES)
    ) or list(DEFAULT_BRANCH_NAMES)

    return KBConfig(
        project_name=str(raw.get("project_name") or DEFAULT_PROJECT_NAME).strip() or DEFAULT_PROJECT_NAME,
        kb_root=resolved_kb_root,
        code_root=resolved_code_root,
        out_dir=resolved_out_dir,
        active_since=active_since,
        default_branches=default_branches,
        max_card_lines=max_card_lines,
        domains=_as_str_list(raw.get("domains")),
        core_tables=[t.lower() for t in _as_str_list(raw.get("core_tables"))],
        preserve_schema_prefixes=[p.lower() for p in _as_str_list(raw.get("preserve_schema_prefixes"))],
        java_package_prefixes=_as_str_list(raw.get("java_package_prefixes")),
        fe_api_prefixes=fe_prefixes,
        service_repo_map=_as_str_dict(raw.get("service_repo_map"), lower_keys=True),
        url_hint_repo_map=_as_str_dict(raw.get("url_hint_repo_map"), lower_keys=True),
        frontend_isolation_prefixes=_as_str_list(raw.get("frontend_isolation_prefixes")),
        uncloned_known_gaps=_normalize_uncloned_gaps(raw.get("uncloned_known_gaps")),
        forbidden_link_patterns=forbidden_links,
        require_nonempty_tables=require_nonempty,
        triggers=_normalize_triggers(raw.get("triggers")),
        capability_known_gaps=_normalize_capability_gaps(raw.get("capability_known_gaps")),
        e1_runtime_file=str(raw.get("e1_runtime_file") or DEFAULT_E1_RUNTIME_FILE).strip() or DEFAULT_E1_RUNTIME_FILE,
        config_path=found_cfg,
    )
