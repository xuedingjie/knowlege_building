#!/usr/bin/env python3
"""
Deterministic, read-only ProofCore scanner and KB card indexer for ProofKB.

In default git mode, strictly reads repository source files via
`git -C <repo> archive --format=tar <default_ref>` streamed into memory
(NEVER runs `git checkout`, NEVER pollutes default-branch facts with dirty
working trees or unmerged feature branches).

An explicit `--scan-working-tree` flag enables direct disk scanning for
non-git demo or monorepo subdirectories.

Zero external dependencies by default (Python 3 standard library only),
with optional dual-channel Tree-sitter AST upgrade (`ast_extractor.py`) and
automatic zero-dependency regex fallback when `tree_sitter` is not installed.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime as dt
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tarfile
import time
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

# Ensure sibling module import works both as script and as package
_THIS_DIR = pathlib.Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

try:
    from . import ast_extractor
    from .config_loader import (
        DEFAULT_ACTIVE_SINCE,
        DEFAULT_E1_RUNTIME_FILE,
        DEFAULT_FE_API_PREFIXES,
        KBConfig,
        VALID_E1_RESOURCE_TYPES,
        VALID_E1_STATUSES,
        load_config,
    )
except ImportError:
    import ast_extractor  # type: ignore[no-redef]
    from config_loader import (  # type: ignore[no-redef]
        DEFAULT_ACTIVE_SINCE,
        DEFAULT_E1_RUNTIME_FILE,
        DEFAULT_FE_API_PREFIXES,
        KBConfig,
        VALID_E1_RESOURCE_TYPES,
        VALID_E1_STATUSES,
        load_config,
    )

# Ensure UTF-8 output on Windows consoles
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

MAX_FILE_BYTES = 512 * 1024  # 512 KB cap to skip minified/generated blobs

SYSTEM_SCHEMAS: Set[str] = {
    "information_schema",
    "performance_schema",
    "mysql",
    "sys",
    "pg_catalog",
    "pg_temp",
}

SQL_STOP_TABLES: Set[str] = {
    "select", "from", "where", "set", "values", "into", "join", "inner", "left",
    "right", "outer", "cross", "on", "as", "and", "or", "not", "in", "is", "null",
    "true", "false", "case", "when", "then", "else", "end", "by", "group", "having",
    "limit", "offset", "union", "all", "distinct", "dual", "table", "tables",
    "index", "exists", "if", "temp", "tmp", "information_schema", "performance_schema",
    "mysql", "sys", "update", "delete", "insert", "replace", "create", "drop",
    "alter", "show", "desc", "asc", "count", "sum", "max", "min", "avg", "concat",
    "coalesce", "ifnull", "cast", "convert", "date", "now", "unix_timestamp",
    "subquery", "json_table", "lateral", "with", "recursive", "using", "force",
    "ignore", "low_priority", "quick", "delayed", "high_priority", "straight_join",
    "natural", "full", "partition", "over", "window", "rows", "range", "current",
    "row", "unbounded", "preceding", "following", "interval", "day", "hour", "minute",
    "second", "month", "year", "week", "default", "key", "primary", "foreign",
    "references", "constraint", "check", "unique", "between", "like", "regexp",
    "rlike", "escape", "binary", "collate", "character", "charset", "engine",
    "comment", "auto_increment", "unsigned", "signed", "int", "bigint", "varchar",
    "char", "text", "decimal", "datetime", "timestamp", "boolean", "bool", "float",
    "double", "blob", "json", "enum", "begin", "commit", "rollback", "transaction",
    "lock", "unlock", "read", "write", "share", "mode", "for", "of", "no", "wait",
    "skip", "locked", "only", "first", "next", "last", "nulls", "any", "some",
    "each", "trigger", "procedure", "function", "view", "database", "schema",
    "this", "that", "self", "super", "class", "interface", "package", "import",
    "return", "throw", "try", "catch", "finally", "new", "void", "public", "private",
    "protected", "static", "final", "abstract", "synchronized", "volatile",
    "string", "integer", "long", "object", "list", "map", "array", "error", "err",
    "data", "info", "item", "items", "result", "results", "value", "param", "params",
    "query", "sql", "db", "conn", "ctx", "req", "resp", "res", "id", "ids", "type",
    "status", "name", "code", "msg", "message", "time", "date_format", "substr",
    "substring", "trim", "lower", "upper", "length", "round", "floor", "ceil",
    "abs", "mod", "power", "sqrt", "rand", "uuid", "md5", "sha1", "sha2",
    "the", "to", "at", "be", "we", "it", "an", "do", "up", "go", "ok",
}

PRUNE_DIRS: Set[str] = {
    ".git", "node_modules", "vendor", "target", "dist", "build", ".idea", "__pycache__",
    ".venv", "venv", ".gradle", ".mvn", ".next", ".nuxt", ".cache", "coverage",
    "out", "bin", "obj", ".pytest_cache", "_proofcore",
}

GROUP_CONTAINER_NAMES: Set[str] = {
    "backend", "frontend", "services", "apps", "packages", "clients", "libs",
    "microservices", "modules", "java", "go", "golang", "php", "python",
    "node", "web", "mobile", "workers", "servers",
}

FRONTEND_DIR_HINTS: Set[str] = {
    "frontend", "fe", "web", "ui", "client", "clients", "portal", "h5",
    "miniapp", "miniprogram", "mobile", "storefront", "dashboard",
}

REPO_MANIFEST_FILES: Set[str] = {
    "pom.xml", "build.gradle", "build.gradle.kts", "go.mod", "package.json",
    "composer.json", "pyproject.toml", "setup.py", "requirements.txt",
    "Cargo.toml", "Makefile", "Dockerfile", "manage.py",
}

SCAN_EXTS: Set[str] = {
    ".java", ".xml", ".go", ".php", ".py", ".js", ".ts", ".jsx", ".tsx", ".vue",
    ".sql", ".lua",
}

BACKEND_SQL_EXTS: Set[str] = {".java", ".xml", ".go", ".php", ".py", ".sql"}
FRONTEND_EXTS: Set[str] = {".js", ".ts", ".jsx", ".tsx", ".vue"}

JAVA_STDLIB_PREFIXES: Tuple[str, ...] = (
    "java.", "javax.", "jakarta.", "org.springframework.", "org.apache.",
    "org.slf4j.", "lombok.", "com.fasterxml.", "com.google.", "io.swagger.",
    "io.netty.", "org.junit.", "org.mockito.", "org.redisson.",
    "com.baomidou.", "com.alibaba.", "cn.hutool.", "org.hibernate.",
    "org.mybatis.", "reactor.", "io.micrometer.", "org.aspectj.",
)

# Regexes compiled once
RE_TEST_PATH = re.compile(
    r"(?:^|/)(?:test|tests|__tests__|spec|specs|mock|mocks|fixtures|node_modules|vendor|dist|build|target)/|"
    r"(?:_test\.go|Test\.java|Tests\.java|\.spec\.[jt]sx?|\.test\.[jt]sx?|_test\.php|_test\.py|test_[^/]+\.py)$",
    re.IGNORECASE,
)
RE_MINIFIED = re.compile(
    r"(?:\.(?:min|bundle|chunk)\.(?:js|css)|(?:^|/)chunk[-.][a-zA-Z0-9._-]+\.(?:js|css))$",
    re.IGNORECASE,
)
RE_FE_STATIC_ASSET = re.compile(
    r"\.(?:png|jpe?g|gif|svg|webp|ico|bmp|css|scss|less|js|mjs|cjs|ts|jsx|tsx|html?|vue|woff2?|ttf|eot|mp3|mp4|pdf|json|map)(?:[?#].*)?$",
    re.IGNORECASE,
)

# SQL table patterns
RE_SQL_INSERT = re.compile(
    r"\b(?:INSERT\s+(?:LOW_PRIORITY\s+|DELAYED\s+|HIGH_PRIORITY\s+)?(?:IGNORE\s+)?INTO|REPLACE\s+(?:LOW_PRIORITY\s+|DELAYED\s+)?INTO)\s+"
    r"(?:`?([a-zA-Z0-9_]+)`?\s*\.\s*)?`?([a-zA-Z][a-zA-Z0-9_]{1,63})`?",
    re.IGNORECASE,
)
RE_SQL_UPDATE = re.compile(
    r"\bUPDATE\s+(?:LOW_PRIORITY\s+)?(?:IGNORE\s+)?"
    r"(?:`?([a-zA-Z0-9_]+)`?\s*\.\s*)?`?([a-zA-Z][a-zA-Z0-9_]{1,63})`?"
    r"(?:\s+(?:AS\s+)?[a-zA-Z][a-zA-Z0-9_]{0,20})?\s+(?:SET\b|<set\b)",
    re.IGNORECASE,
)
RE_SQL_UPDATE_XML = re.compile(
    r"\bUPDATE\s+(?:LOW_PRIORITY\s+)?(?:IGNORE\s+)?"
    r"(?:`?([a-zA-Z0-9_]+)`?\s*\.\s*)?`?([a-zA-Z][a-zA-Z0-9_]{1,63})`?\b",
    re.IGNORECASE,
)
RE_SQL_DELETE = re.compile(
    r"\bDELETE\s+(?:[a-zA-Z0-9_,*\s]{0,25}?\s+)?FROM\s+"
    r"(?:`?([a-zA-Z0-9_]+)`?\s*\.\s*)?`?([a-zA-Z][a-zA-Z0-9_]{1,63})`?",
    re.IGNORECASE,
)
RE_SQL_FROM_JOIN = re.compile(
    r"\b(?:FROM|JOIN)\s+"
    r"(?:`?([a-zA-Z0-9_]+)`?\s*\.\s*)?`?([a-zA-Z][a-zA-Z0-9_]{1,63})`?(?!\s+BY\b|\s*\()",
    re.IGNORECASE,
)

# ORM / framework table patterns
RE_JAVA_TABLENAME = re.compile(
    r'@TableName\s*\(\s*(?:value\s*=\s*)?"([^"]+)"'
)
RE_JAVA_JPA_TABLE = re.compile(
    r'@Table\s*\(\s*(?:[^)]*?\bname\s*=\s*)?"([^"]+)"'
)
RE_GO_TABLENAME_FUNC = re.compile(
    r'func\s*\([^)]+\)\s*TableName\s*\(\s*\)\s*string'
)
RE_GO_RETURN_STR = re.compile(r'return\s+"([a-zA-Z0-9_.`]+)"')
RE_GO_GORM_TABLE = re.compile(r'\.Table\(\s*"([a-zA-Z0-9_.`\s]+?)"\s*\)')
RE_PHP_TABLE_PROP = re.compile(
    r'protected\s+\$(?:_?table|name)\s*=\s*[\'"]([a-zA-Z0-9_.`]+)[\'"]'
)
RE_PHP_DB_TABLE = re.compile(
    r'(?:Db::(?:table|name)|->table)\(\s*[\'"]([a-zA-Z0-9_.`\s]+?)[\'"]\s*\)'
)
RE_PY_SQLALCHEMY_TABLENAME = re.compile(
    r'^\s*__tablename__\s*=\s*[\'"]([a-zA-Z0-9_.]+)[\'"]'
)
RE_PY_SQLALCHEMY_TABLE = re.compile(
    r'\bTable\s*\(\s*[\'"]([a-zA-Z0-9_.]+)[\'"]'
)
RE_PY_DJANGO_DB_TABLE = re.compile(
    r'^\s*db_table\s*=\s*[\'"]([a-zA-Z0-9_.]+)[\'"]'
)
RE_PY_CLASS_DECL = re.compile(r'^\s*class\s+([A-Z][A-Za-z0-9_]*)\s*(?:\(([^)]*)\))?\s*:')

# Lock call-site anchors
RE_REDISSON_LOCK_CALL = re.compile(
    r'\b[A-Za-z0-9_]*(?:[Rr]edisson|[Rr]edis)[A-Za-z0-9_]*\.(?:getLock|getFairLock|getReadWriteLock|getSpinLock|getMultiLock)\s*\('
)
RE_REDIS_LOCK_ANN_CALL = re.compile(
    r'@(?:DistributedLock|RedisLock|RedissonLock|Lock4j|Lock)\s*\('
)
RE_JAVA_SETIFABSENT_CALL = re.compile(r'\.(?:setIfAbsent|setNX|setNx)\s*\(')
RE_JAVA_REDIS_TRYLOCK_CALL = re.compile(
    r'\b[A-Za-z0-9_]*[Rr]edis[A-Za-z0-9_]*\.tryLock\s*\('
)
BARE_NOISE_LOCK_KEYS: Set[str] = {
    "key", "k", "lockkey", "lock_key", "lockname", "lock_name", "name", "flag", "topic",
}
RE_GO_SETNX_CALL = re.compile(r'\.(?:SetNX|SetArgs)\s*\(')
RE_PHP_SETNX_CALL = re.compile(r'->(?:setnx|setNx)\s*\(')
RE_PHP_SET_CALL = re.compile(r'->set\s*\(', re.IGNORECASE)
RE_PY_REDIS_SET_CALL = re.compile(r'\.(?:set|setnx)\s*\(')
RE_PY_REDIS_LOCK_CALL = re.compile(r'\b[A-Za-z0-9_]*(?:redis|cache|rds|client|r)[A-Za-z0-9_]*\.lock\s*\(', re.IGNORECASE)
RE_FOR_UPDATE = re.compile(
    r'\bFOR\s+UPDATE\b|->lockForUpdate\s*\(|clause\.Locking\s*\{\s*Strength\s*:\s*"UPDATE"|\.with_for_update\s*\(|\.select_for_update\s*\(',
    re.IGNORECASE,
)
RE_LUA_LOCK = re.compile(
    r"redis\.call\s*\(\s*['\"](?:set|setnx)['\"][^)]{0,160}['\"]NX['\"]",
    re.IGNORECASE,
)

# Constant definitions for lock key resolution
RE_JAVA_STR_CONST = re.compile(
    r'(?:final\s+)?String\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*("[^"\n]{2,120}"(?:\s*\+\s*[^;\n]{1,80})?)'
)
RE_GO_STR_CONST = re.compile(
    r'(?:const\s+|var\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:string\s*)?:?=\s*"([^"\n]{2,120})"'
)
RE_PHP_STR_CONST = re.compile(
    r'(?:const\s+([A-Za-z_][A-Za-z0-9_]*)|(\$[A-Za-z_][A-Za-z0-9_]*))\s*=\s*[\'"]([^\'\"\n]{2,120})[\'"]'
)
RE_PY_STR_CONST = re.compile(
    r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*str\s*)?=\s*(f)?[\'"]([^\'\"\n]{2,120})[\'"]'
)

# Entrypoints
RE_XXL_JOB = re.compile(r'@XxlJob\s*\(\s*(?:value\s*=\s*)?"([^"]+)"')
RE_SCHEDULED = re.compile(r'@Scheduled\s*\(([^)]{0,240})\)')
RE_KAFKA_LISTENER = re.compile(r'@KafkaListener\s*\(')
RE_ROCKETMQ_LISTENER = re.compile(r'@RocketMQMessageListener\s*\(')
RE_RABBITMQ_LISTENER = re.compile(r'@RabbitListener\s*\(')
RE_FEIGN_CLIENT = re.compile(r'@FeignClient\s*\(')
RE_SPRING_METHOD_MAP = re.compile(
    r'@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)\s*\('
)
RE_JAVA_METHOD_SIG = re.compile(
    r'(?:public|protected|private)\s+[\w<>\[\],\s?]+\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\('
)
RE_GO_GIN_GROUP = re.compile(
    r'(?:([A-Za-z_][A-Za-z0-9_]*)\s*:?=\s*)?([A-Za-z_][A-Za-z0-9_.]*)\.Group\s*\(\s*"([^"]+)"'
)
RE_GO_GIN_ROUTE = re.compile(
    r'([A-Za-z_][A-Za-z0-9_.]*)\.(GET|POST|PUT|DELETE|PATCH|Any|Handle|Get|Post|Put|Delete|Patch)\s*\(\s*"([^"]+)"'
)
RE_GO_HTTP_HANDLE = re.compile(r'HandleFunc\s*\(\s*"([^"]+)"')
RE_GO_COBRA_USE = re.compile(r'\bUse\s*:\s*"([a-zA-Z0-9_:-]+)"')
RE_GO_CRON = re.compile(r'\.AddFunc\s*\(\s*"([^"]+)"\s*,\s*([^)]+)\)')
RE_GO_GOCRON = re.compile(r'\.(?:Every|Cron)\s*\([^)]*\).*?\.Do\s*\(\s*([A-Za-z0-9_.]+)')
RE_PHP_ROUTE = re.compile(
    r'Route::(get|post|put|delete|any|rule)\s*\(\s*[\'"]([^\'"]+)[\'"]',
    re.IGNORECASE,
)
RE_PHP_ROUTE_GROUP = re.compile(
    r'Route::group\s*\(\s*[\'"]([^\'"]*)[\'"]',
    re.IGNORECASE,
)
RE_PHP_APP_ROUTE_FILE = re.compile(r"^app/([^/]+)/route/.+\.php$", re.IGNORECASE)
RE_PHP_QUOTED = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
RE_PHP_ACTION = re.compile(r'public\s+function\s+([a-zA-Z0-9_]+)Action\s*\(')
RE_PHP_CTRL_METHOD = re.compile(r'public\s+function\s+([a-zA-Z][a-zA-Z0-9_]*)\s*\(')
PHP_CTRL_SKIP_METHODS: Set[str] = {
    "initialize", "init", "beforeaction", "afteraction", "success", "error",
    "result", "json", "render", "redirect", "middleware", "validate",
    "getinstance", "assign", "fetch", "display", "construct",
}
RE_PHP_CMD_NAME = re.compile(r'->setName\s*\(\s*[\'"]([^\'"]+)[\'"]\s*\)')
RE_PY_ROUTER_PREFIX = re.compile(
    r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:APIRouter|Blueprint)\s*\(([^)]*)\)'
)
RE_PY_HTTP_DECORATOR = re.compile(
    r'^\s*@([A-Za-z_][A-Za-z0-9_.]*)\.(get|post|put|delete|patch|route|api_route)\s*\(\s*(?:path\s*=\s*)?[\'"]([^\'"]+)[\'"]'
)
RE_PY_TASK_DECORATOR = re.compile(
    r'^\s*@(?:[A-Za-z_][A-Za-z0-9_.]*\.(?:task|scheduled_job)|shared_task)\b'
)
RE_PY_DEF_NAME = re.compile(r'^\s*(?:async\s+)?def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(')

# Enums & Constants
RE_JAVA_ENUM_DECL = re.compile(r'public\s+enum\s+([A-Za-z_][A-Za-z0-9_]*)')
RE_JAVA_ENUM_ENTRY = re.compile(
    r'^\s*([A-Z][A-Z0-9_]{1,50})\s*\(\s*(-?\d+|"[^"]{1,40}")\s*(?:,\s*"([^"]{0,80})")?'
)
RE_JAVA_ENUM_SIMPLE = re.compile(r'^\s*([A-Z][A-Z0-9_]{1,50})\s*[,;]\s*$')
RE_GO_CONST_ENTRY = re.compile(
    r'^\s*([A-Za-z_][A-Za-z0-9_]{2,50})\s*(?:[a-zA-Z0-9_.*]+)?\s*=\s*(-?\d+|"[^"]{1,60}")'
)
RE_PHP_CONST_ENTRY = re.compile(
    r'^\s*(?:public\s+|private\s+|protected\s+)?const\s+([A-Z][A-Z0-9_]{2,60})\s*=\s*(-?\d+|[\'"][^\'"]{1,60}[\'"])'
)
RE_PY_ENUM_DECL = re.compile(
    r'^\s*class\s+([A-Z][A-Za-z0-9_]*)\s*\([^)]*\b(?:Enum|IntEnum|StrEnum|Flag|IntFlag)\b[^)]*\)\s*:'
)
RE_PY_ENUM_ENTRY = re.compile(
    r'^\s+([A-Z][A-Z0-9_]{1,50})\s*=\s*(-?\d+|[\'"][^\'"]{1,60}[\'"])'
)

TARGET_ENUM_HINT = re.compile(
    r'(?:Enum|Const|Status|State|Type|Code|Mode|Kind|Role|Action|Event|Category|'
    r'Phase|Stage|Level|Channel|Method|Reason|Flow|Order|Pay|Bill|User|Account|'
    r'Product|Inventory|Stock|Shipping|Refund|Coupon|Risk|Auth|Error)',
    re.IGNORECASE,
)

# Chinese + English tokenizer for FTS5
RE_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
RE_ENG_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]*")
RE_DOTTED_NUM = re.compile(r"^\d+(?:\.\d+)+$")
RE_UNIT_NUM = re.compile(
    r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?=(?:元|块|秒|次|%|个|条|页|万|千|小时|分钟|ms\b|px\b|kb\b|mb\b|gb\b))",
    re.IGNORECASE,
)


def tokenize_for_fts(text: str) -> str:
    """Emit lowercase English/code tokens (plus split sub-tokens) and CJK bigrams."""
    if not text:
        return ""
    cleaned = RE_UNIT_NUM.sub(" ", text)
    tokens: List[str] = []
    for m in RE_ENG_TOKEN.finditer(cleaned):
        tok = m.group(0).lower().strip("._/:-")
        if not tok:
            continue
        tokens.append(tok)
        if RE_DOTTED_NUM.match(tok):
            continue
        if any(sep in tok for sep in ("_", "-", "/", ":", ".")):
            for part in re.split(r"[_\-/:.]+", tok):
                if len(part) >= 2:
                    tokens.append(part)
    for m in RE_CJK_RUN.finditer(cleaned):
        run = m.group(0)
        n = len(run)
        if n == 1:
            tokens.append(run)
        else:
            for i in range(n - 1):
                tokens.append(run[i : i + 2])
    return " ".join(tokens)


def parse_frontmatter(md_text: str) -> Tuple[Optional[Dict[str, Any]], str, List[str]]:
    """
    Pure-stdlib YAML frontmatter parser for ProofKB card schema.
    Returns (metadata_dict_or_None, body_text, errors).
    """
    errors: List[str] = []
    text = md_text.lstrip("\ufeff")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, ["Missing opening '---' YAML frontmatter delimiter"]

    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return None, text, ["Missing closing '---' YAML frontmatter delimiter"]

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\r\n")
    data: Dict[str, Any] = {}
    current_list_key: Optional[str] = None

    for lineno, raw_line in enumerate(fm_lines, start=2):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current_list_key is None:
                errors.append(f"Line {lineno}: list item without parent key")
                continue
            val = _parse_yaml_scalar(stripped[2:].strip())
            if not isinstance(data.get(current_list_key), list):
                data[current_list_key] = []
            data[current_list_key].append(val)
            continue

        if ":" not in raw_line:
            errors.append(f"Line {lineno}: invalid frontmatter line '{stripped}'")
            continue

        key, rest = raw_line.split(":", 1)
        key = key.strip()
        val_str = _strip_inline_yaml_comment(rest).strip()
        current_list_key = None

        if val_str == "":
            data[key] = []
            current_list_key = key
        elif val_str.startswith("[") and val_str.endswith("]"):
            data[key] = _parse_yaml_inline_list(val_str[1:-1])
        else:
            data[key] = _parse_yaml_scalar(val_str)

    return data, body, errors


def _strip_inline_yaml_comment(s: str) -> str:
    in_single = False
    in_double = False
    in_bracket = 0
    for idx, ch in enumerate(s):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch == "[":
                in_bracket += 1
            elif ch == "]":
                in_bracket = max(0, in_bracket - 1)
            elif ch == "#" and (idx == 0 or s[idx - 1].isspace()):
                return s[:idx]
    return s


def _parse_yaml_scalar(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _parse_yaml_inline_list(inner: str) -> List[str]:
    inner = inner.strip()
    if not inner:
        return []
    items: List[str] = []
    buf: List[str] = []
    in_single = False
    in_double = False
    for ch in inner:
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif ch == "," and not in_single and not in_double:
            tok = _parse_yaml_scalar("".join(buf))
            if tok != "":
                items.append(tok)
            buf = []
        else:
            buf.append(ch)
    last = _parse_yaml_scalar("".join(buf))
    if last != "":
        items.append(last)
    return items


def run_git(repo_dir: pathlib.Path, args: Sequence[str], timeout: int = 30) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip()
    except Exception:
        return 1, ""


def _infer_category(rel_parts: Tuple[str, ...], repo_name: str) -> str:
    parts_low = [p.lower() for p in rel_parts]
    if any(p in FRONTEND_DIR_HINTS for p in parts_low):
        return "frontend"
    low = repo_name.lower()
    if re.search(r"(?:^|[-_])(frontend|fe|web|ui|h5|weapp|miniapp|storefront|portal)(?:$|[-_])", low):
        return "frontend"
    return "backend"


def infer_lang(category: str, rel_path: str, repo_name: str) -> str:
    if category == "frontend":
        return "js/ts"
    parts = [p.lower() for p in rel_path.split("/") if p]
    for seg in parts:
        if seg in ("java", "go", "php", "python"):
            return seg
        if seg == "golang":
            return "go"
    low = repo_name.lower()
    if re.search(r"(?:^|[-_])(py|python|fastapi|django|flask)(?:$|[-_])", low):
        return "python"
    if re.search(r"(?:^|[-_])(node|ts|js|react|vue|next|nuxt)(?:$|[-_])", low):
        return "js/ts"
    if re.search(r"(?:^|[-_])(go|golang)(?:$|[-_])", low):
        return "go"
    if re.search(r"(?:^|[-_])(php|laravel|thinkphp)(?:$|[-_])", low):
        return "php"
    if re.search(r"(?:^|[-_])(java|spring)(?:$|[-_])", low):
        return "java"
    return "other"


def _dir_has_scannable_files(root_dir: pathlib.Path, max_depth: int = 4) -> bool:
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dp = pathlib.Path(dirpath)
        depth = len(dp.relative_to(root_dir).parts) if dp != root_dir else 0
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS and not d.startswith(".")]
        for fn in filenames:
            if pathlib.Path(fn).suffix.lower() in SCAN_EXTS:
                return True
        if depth >= max_depth:
            dirnames[:] = []
    return False


def _dir_has_manifest_or_direct_code(d: pathlib.Path) -> bool:
    try:
        for entry in d.iterdir():
            if entry.is_file():
                if entry.name in REPO_MANIFEST_FILES or entry.suffix.lower() in SCAN_EXTS:
                    return True
    except OSError:
        return False
    return False


def discover_repos(
    code_root: pathlib.Path,
    active_since: str,
    uncloned_known_gaps: Sequence[Dict[str, str]] = (),
    scan_working_tree: bool = False,
    default_branches: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Recursively discover repositories up to depth 3 under `code_root`.
    Supports flat `<code_root>/<repo>` and grouped `<code_root>/{backend,frontend,services,apps}/<repo>`.
    When `scan_working_tree=True`, non-git subdirectories are also discovered for direct disk scanning.
    """
    git_dirs: List[pathlib.Path] = []
    working_tree_dirs: List[pathlib.Path] = []

    if code_root.exists():
        # Pass 1: discover all `.git` repositories up to depth 3
        for dirpath, dirnames, filenames in os.walk(code_root):
            dp = pathlib.Path(dirpath)
            rel_parts = dp.relative_to(code_root).parts if dp != code_root else ()
            rel_depth = len(rel_parts)
            if ".git" in dirnames or ".git" in filenames:
                git_dirs.append(dp)
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS and not d.startswith(".")]
            if rel_depth >= 3:
                dirnames[:] = []

        # Pass 2 (optional): discover non-git subdirectories in --scan-working-tree mode
        if scan_working_tree:
            git_dir_set = {p.resolve() for p in git_dirs}
            git_ancestors: Set[pathlib.Path] = set()
            for gd in git_dir_set:
                for anc in gd.parents:
                    git_ancestors.add(anc)

            def walk_wt(cur: pathlib.Path, depth: int) -> None:
                if depth > 3:
                    return
                try:
                    children = sorted(
                        [
                            c for c in cur.iterdir()
                            if c.is_dir() and c.name not in PRUNE_DIRS and not c.name.startswith(".")
                        ],
                        key=lambda p: p.name.lower(),
                    )
                except OSError:
                    return
                for child in children:
                    child_res = child.resolve()
                    if child_res in git_dir_set:
                        continue
                    if child_res in git_ancestors:
                        walk_wt(child, depth + 1)
                        continue
                    if _dir_has_manifest_or_direct_code(child):
                        working_tree_dirs.append(child)
                        continue
                    # Group container (e.g. backend/, frontend/, services/, apps/)
                    if depth < 3 and child.name.lower() in GROUP_CONTAINER_NAMES:
                        walk_wt(child, depth + 1)
                        continue
                    # Check if child is a nested container whose direct children have manifests
                    if depth < 3:
                        try:
                            grandkids = [
                                g for g in child.iterdir()
                                if g.is_dir() and g.name not in PRUNE_DIRS and not g.name.startswith(".")
                            ]
                        except OSError:
                            grandkids = []
                        if grandkids and any(_dir_has_manifest_or_direct_code(g) for g in grandkids) and not (child / "src").is_dir():
                            walk_wt(child, depth + 1)
                            continue
                    if _dir_has_scannable_files(child):
                        working_tree_dirs.append(child)

            if code_root.resolve() not in git_dir_set:
                walk_wt(code_root, 1)
                if not git_dirs and not working_tree_dirs and _dir_has_scannable_files(code_root):
                    working_tree_dirs.append(code_root)

    discovered: List[Tuple[pathlib.Path, bool]] = (
        [(p, True) for p in git_dirs] + [(p, False) for p in working_tree_dirs]
    )
    discovered.sort(key=lambda item: item[0].as_posix().lower())

    seen_names: Set[str] = set()
    records: List[Dict[str, Any]] = []
    today_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    for rd, is_git in discovered:
        rel_parts = rd.relative_to(code_root).parts if rd != code_root else ()
        rel_path = "/".join(rel_parts) if rel_parts else "."
        if len(rel_parts) == 0:
            repo_name = rd.name
        elif len(rel_parts) == 1:
            repo_name = rel_parts[0]
        else:
            repo_name = "__".join(rel_parts)

        base_name = repo_name
        suffix_idx = 2
        while repo_name in seen_names:
            repo_name = f"{base_name}__{suffix_idx}"
            suffix_idx += 1
        seen_names.add(repo_name)

        cat = _infer_category(rel_parts, repo_name)
        lang = infer_lang(cat, rel_path, repo_name)

        if not is_git:
            records.append(
                {
                    "repo": repo_name,
                    "abs_path": str(rd),
                    "rel_path": rel_path,
                    "category": cat,
                    "lang": lang,
                    "default_ref": "working_tree",
                    "master_sha": "working_tree",
                    "default_sha": "working_tree",
                    "master_date": today_str,
                    "workspace_branch": "working_tree",
                    "workspace_head": "working_tree",
                    "ahead_of_master": 0,
                    "behind_master": 0,
                    "diverged": 0,
                    "status": "active",
                    "scanned_files": 0,
                }
            )
            continue

        default_ref = ""
        master_sha = ""
        branch_names = [b.strip() for b in (default_branches or ("master", "main")) if b and b.strip()]
        # 1. Check remote default branch symbolic-ref first (`refs/remotes/origin/HEAD`)
        rc_sym, out_sym = run_git(rd, ["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"])
        candidates: List[Tuple[str, str]] = []
        if rc_sym == 0 and out_sym:
            sym_full = out_sym.splitlines()[0].strip()
            sym_short = sym_full.replace("refs/remotes/", "", 1) if sym_full.startswith("refs/remotes/") else sym_full
            candidates.append((sym_full, sym_short))
        for bname in branch_names:
            candidates.append((f"refs/remotes/origin/{bname}", f"origin/{bname}"))
        for bname in branch_names:
            candidates.append((f"refs/heads/{bname}", bname))

        seen_cands: Set[str] = set()
        for cand_full, cand_short in candidates:
            if cand_full in seen_cands:
                continue
            seen_cands.add(cand_full)
            rc, out = run_git(rd, ["rev-parse", "--verify", "--quiet", cand_full])
            if rc == 0 and out:
                default_ref = cand_short
                master_sha = out.splitlines()[0].strip()
                break

        # Never silently archive an unmerged feature branch when no default branch matched.
        # Only fall back to HEAD when detached or on a single-branch repo with no feature divergence;
        # otherwise skip as `empty` and warn so `default_branches` can be configured explicitly.
        if not default_ref or not master_sha:
            rc_br, out_br = run_git(rd, ["for-each-ref", "--format=%(refname:short)", "refs/heads"])
            local_branches = [b.strip() for b in out_br.splitlines() if b.strip()] if rc_br == 0 else []
            rc_cur, out_cur = run_git(rd, ["rev-parse", "--abbrev-ref", "HEAD"])
            cur_br = out_cur.splitlines()[0].strip() if rc_cur == 0 and out_cur else ""
            if len(local_branches) <= 1 and (not cur_br or cur_br == "HEAD" or not local_branches):
                rc_h, out_h = run_git(rd, ["rev-parse", "--verify", "--quiet", "HEAD"])
                if rc_h == 0 and out_h:
                    default_ref = "HEAD"
                    master_sha = out_h.splitlines()[0].strip()
            else:
                print(
                    f"[ProofCore WARN] Skipping '{repo_name}': no default branch matched {branch_names} "
                    f"(found local branches {local_branches[:5]}; current={cur_br or 'detached'}). "
                    f"Add your default branch name to `default_branches` in kb.config.json.",
                    file=sys.stderr,
                )

        if (not default_ref or not master_sha) and scan_working_tree:
            records.append(
                {
                    "repo": repo_name,
                    "abs_path": str(rd),
                    "rel_path": rel_path,
                    "category": cat,
                    "lang": lang,
                    "default_ref": "working_tree",
                    "master_sha": "working_tree",
                    "default_sha": "working_tree",
                    "master_date": today_str,
                    "workspace_branch": "working_tree",
                    "workspace_head": "working_tree",
                    "ahead_of_master": 0,
                    "behind_master": 0,
                    "diverged": 0,
                    "status": "active",
                    "scanned_files": 0,
                }
            )
            continue

        master_date = ""
        if default_ref:
            rc, out = run_git(rd, ["show", "-s", "--format=%cs", default_ref])
            if rc == 0 and out:
                master_date = out.splitlines()[0].strip()

        rc_b, wb = run_git(rd, ["symbolic-ref", "--short", "-q", "HEAD"])
        workspace_branch = wb if (rc_b == 0 and wb) else "HEAD(detached)"
        rc_h, wh = run_git(rd, ["rev-parse", "--verify", "--quiet", "HEAD"])
        workspace_head = wh if (rc_h == 0 and wh) else ""

        behind_master = 0
        ahead_of_master = 0
        if default_ref and workspace_head:
            rc_lr, lr_out = run_git(rd, ["rev-list", "--left-right", "--count", f"{default_ref}...HEAD"])
            if rc_lr == 0 and lr_out:
                parts = lr_out.split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    behind_master = int(parts[0])
                    ahead_of_master = int(parts[1])

        diverged = 0
        default_short_branch = default_ref.split("/", 1)[-1] if "/" in default_ref else default_ref
        allowed_clean_branches = set(branch_names) | {default_short_branch, "HEAD(detached)"}
        if default_ref and (
            workspace_branch not in allowed_clean_branches
            or ahead_of_master > 0
        ):
            diverged = 1

        if not default_ref or not master_sha:
            status = "empty"
        elif master_date >= active_since:
            status = "active"
        else:
            status = "dormant"

        records.append(
            {
                "repo": repo_name,
                "abs_path": str(rd),
                "rel_path": rel_path,
                "category": cat,
                "lang": lang,
                "default_ref": default_ref,
                "master_sha": master_sha,
                "default_sha": master_sha,
                "master_date": master_date,
                "workspace_branch": workspace_branch,
                "workspace_head": workspace_head,
                "ahead_of_master": ahead_of_master,
                "behind_master": behind_master,
                "diverged": diverged,
                "status": status,
                "scanned_files": 0,
            }
        )

    # Register configured uncloned known gaps
    for gap in uncloned_known_gaps:
        g_repo = str(gap.get("repo") or "").strip()
        if g_repo and g_repo not in seen_names:
            seen_names.add(g_repo)
            records.append(
                {
                    "repo": g_repo,
                    "abs_path": "",
                    "rel_path": str(gap.get("rel_path") or f"uncloned/{g_repo}"),
                    "category": str(gap.get("category") or "backend"),
                    "lang": str(gap.get("lang") or "other"),
                    "default_ref": "",
                    "master_sha": "",
                    "default_sha": "",
                    "master_date": "",
                    "workspace_branch": "",
                    "workspace_head": "",
                    "ahead_of_master": 0,
                    "behind_master": 0,
                    "diverged": 0,
                    "status": "uncloned_known_gap",
                    "scanned_files": 0,
                    "note": str(gap.get("note") or ""),
                }
            )
    return records


def normalize_table_name(
    schema: Optional[str],
    raw_table: str,
    preserve_schema_prefixes: Sequence[str] = (),
) -> Optional[str]:
    if not raw_table:
        return None
    tok = raw_table.strip().strip("`\"'").split()[0]
    if "." in tok:
        parts = tok.split(".", 1)
        schema = parts[0].strip("`\"'")
        tok = parts[1].strip("`\"'")
    sc = schema.strip("`\"'").lower() if schema else ""
    if sc in SYSTEM_SCHEMAS:
        return None
    t = tok.lower()
    if len(t) < 2 or len(t) > 64:
        return None
    if not re.match(r"^[a-z][a-z0-9_]*$", t):
        return None
    if t in SQL_STOP_TABLES:
        return None
    if sc and sc in preserve_schema_prefixes and re.match(r"^[a-z][a-z0-9_]*$", sc):
        return f"{sc}.{t}"
    return t


def _clean_snippet(line: str, max_len: int = 180) -> str:
    s = " ".join(line.strip().split())
    if len(s) > max_len:
        return s[: max_len - 3] + "..."
    return s


def _extract_balanced_parens(text: str, open_idx: int, max_chars: int = 320) -> str:
    """Extract balanced content inside `(...)` starting at `open_idx`, respecting quotes."""
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] != "(":
        return ""
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    end_limit = min(len(text), open_idx + max_chars)
    for i in range(open_idx, end_limit):
        ch = text[i]
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double):
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[open_idx + 1 : i].strip()
    return text[open_idx + 1 : end_limit].strip()


def _split_top_level_args(arg_str: str) -> List[str]:
    """Split comma-separated arguments at nesting depth 0, respecting quotes."""
    args: List[str] = []
    buf: List[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in arg_str:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double):
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double:
            if ch in "([{":
                depth += 1
                buf.append(ch)
            elif ch in ")]}":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif ch == "," and depth == 0:
                args.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        args.append(tail)
    return args


def _normalize_format_placeholders(val: str) -> str:
    s = re.sub(r"%[0-9$#+.\-]*[a-zA-Z]", "{var}", val)
    s = re.sub(r"\{[^{}]{1,40}\}", "{var}", s)
    return s


def _resolve_lock_expr(
    expr: str,
    file_consts: Dict[str, str],
    repo_consts: Dict[str, str],
) -> str:
    expr_s = expr.strip()

    def lookup_sym(sym: str) -> Optional[str]:
        s = sym.strip()
        short = s.split(".")[-1]
        for store in (file_consts, repo_consts):
            if s in store and not store[s].startswith("__REF__:"):
                return store[s]
            if short in store and not store[short].startswith("__REF__:"):
                return store[short]
        return None

    # Handle Python f-strings: f"prefix:{order_id}"
    mf = re.match(r'^f(["\'])(.{1,140})\1$', expr_s)
    if mf:
        inner = mf.group(2)
        # Resolve `{CONST}` references when the symbol is a known constant
        def _sub_fvar(m_var: re.Match[str]) -> str:
            v = lookup_sym(m_var.group(1))
            return v if v else "{var}"

        resolved = re.sub(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}", _sub_fvar, inner)
        return _normalize_format_placeholders(resolved)[:120]

    # Handle String.format(TEMPLATE, ...) / fmt.Sprintf(TEMPLATE, ...) / sprintf(...)
    m_fmt = re.match(r"^(?:String\.format|fmt\.Sprintf|sprintf)\s*\(", expr_s)
    if m_fmt:
        inner = _extract_balanced_parens(expr_s, expr_s.index("("))
        fmt_args = _split_top_level_args(inner)
        if fmt_args:
            tpl = fmt_args[0].strip()
            ml = re.match(r'^["\']([^"\']{1,140})["\']$', tpl)
            if ml:
                return _normalize_format_placeholders(ml.group(1))
            resolved_tpl = lookup_sym(tpl)
            if resolved_tpl:
                return _normalize_format_placeholders(resolved_tpl)
            if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", tpl):
                return tpl

    # Handle Python `"prefix:{}".format(...)`
    m_pyfmt = re.match(r'^["\']([^"\']{2,120})["\']\.format\s*\(', expr_s)
    if m_pyfmt:
        return _normalize_format_placeholders(m_pyfmt.group(1))

    # Handle function call key builders like lockKey(orderId)
    m_call = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*\(", expr_s)
    if m_call:
        fn_name = m_call.group(1)
        resolved_fn = lookup_sym(fn_name)
        if resolved_fn:
            return _normalize_format_placeholders(resolved_fn)

    # Resolve concatenated expressions (CONST + "sub:" + id)
    parts = re.split(r"\s*\+\s*", expr_s)
    resolved_pieces: List[str] = []
    has_resolved = False
    for part in parts:
        p = part.strip()
        if not p:
            continue
        mf_part = re.match(r'^f(["\'])(.{1,120})\1$', p)
        if mf_part:
            resolved_pieces.append(_normalize_format_placeholders(mf_part.group(2)))
            has_resolved = True
            continue
        ml = re.match(r'^["\']([^"\']{1,120})["\']$', p)
        if ml:
            resolved_pieces.append(ml.group(1))
            has_resolved = True
            continue
        if re.match(r"^(?:String\.format|fmt\.Sprintf)\s*\(", p):
            sub_res = _resolve_lock_expr(p, file_consts, repo_consts)
            if sub_res and "(" not in sub_res:
                resolved_pieces.append(sub_res)
                has_resolved = True
                continue
        mid = re.match(r"^([A-Za-z_$][A-Za-z0-9_$.]*)", p)
        if mid:
            val = lookup_sym(mid.group(1))
            if val:
                resolved_pieces.append(_normalize_format_placeholders(val))
                has_resolved = True
                continue
        ml_in = re.findall(r'["\']([^"\']{2,100})["\']', p)
        if ml_in:
            resolved_pieces.append(_normalize_format_placeholders(ml_in[0]))
            has_resolved = True

    if has_resolved and resolved_pieces:
        return "".join(resolved_pieces)[:120]

    cleaned = re.sub(r"\s+", " ", expr_s)
    if len(cleaned) > 90:
        cleaned = cleaned[:86]
        if cleaned.count("(") > cleaned.count(")"):
            cleaned = cleaned.split("(", 1)[0].strip() + "(...)"
    elif cleaned.count("(") > cleaned.count(")"):
        cleaned = cleaned.split("(", 1)[0].strip() + "(...)"
    return cleaned[:90]


def _collect_file_consts(ext: str, text: str) -> Dict[str, str]:
    consts: Dict[str, str] = {}
    if ext == ".java":
        for m in RE_JAVA_STR_CONST.finditer(text):
            name, rhs = m.group(1), m.group(2)
            lits = re.findall(r'"([^"\n]{1,100})"', rhs)
            if lits:
                consts[name] = "{var}".join(lits) if len(lits) > 1 else lits[0]
        for m in re.finditer(
            r'(?:final\s+)?String\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_.]*)\s*([^;\n]{0,140});',
            text,
        ):
            var_name, ref_sym, tail = m.group(1), m.group(2), m.group(3).strip()
            if var_name in consts or ref_sym in ("new", "String"):
                continue
            if tail and not tail.startswith("+"):
                continue
            suffix_parts: List[str] = []
            if tail.startswith("+"):
                for part in re.split(r"\s*\+\s*", tail[1:]):
                    p = part.strip()
                    ml = re.match(r'^"([^"\n]{1,100})"$', p)
                    if ml:
                        lit = ml.group(1)
                        suffix_parts.append("{var}" if lit.isdigit() else lit)
                    elif p in consts and not consts[p].startswith("__REF__:"):
                        suffix_parts.append(consts[p])
            suffix = "".join(suffix_parts)
            short = ref_sym.split(".")[-1]
            if ref_sym in consts and not consts[ref_sym].startswith("__REF__:"):
                consts[var_name] = consts[ref_sym] + suffix
            elif short in consts and not consts[short].startswith("__REF__:"):
                consts[var_name] = consts[short] + suffix
            else:
                consts[var_name] = f"__REF__:{ref_sym}|{suffix}" if suffix else f"__REF__:{ref_sym}"
        for m in re.finditer(
            r'String\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*String\.format\(\s*([A-Za-z_][A-Za-z0-9_."]+)',
            text,
        ):
            var_name, arg0 = m.group(1), m.group(2).strip()
            if arg0.startswith('"') and arg0.endswith('"'):
                consts[var_name] = _normalize_format_placeholders(arg0[1:-1])
            elif arg0.split(".")[-1] in consts:
                consts[var_name] = _normalize_format_placeholders(consts[arg0.split(".")[-1]])
            elif re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", arg0):
                consts[var_name] = f"__REF__:{arg0}"
        for m in re.finditer(
            r'(?:private|public|protected)?\s*(?:static\s+)?String\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*\{\s*return\s+([^;\n]+);',
            text,
        ):
            fn_name, ret_expr = m.group(1), m.group(2).strip()
            if fn_name in consts:
                continue
            lits = re.findall(r'"([^"\n]{2,100})"', ret_expr)
            if lits:
                consts[fn_name] = _normalize_format_placeholders("{var}".join(lits) if len(lits) > 1 else lits[0])
            else:
                mref = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*\+", ret_expr)
                if mref:
                    sym = mref.group(1)
                    if sym in consts:
                        consts[fn_name] = consts[sym]
                    elif sym.split(".")[-1] in consts:
                        consts[fn_name] = consts[sym.split(".")[-1]]
    elif ext == ".go":
        for m in RE_GO_STR_CONST.finditer(text):
            consts[m.group(1)] = m.group(2)
        for m in re.finditer(
            r'func\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*string\s*\{\s*return\s+([^\n}]+)',
            text,
        ):
            fn_name, ret_expr = m.group(1), m.group(2).strip()
            mf = re.search(r'fmt\.Sprintf\(\s*"([^"\n]{2,100})"', ret_expr)
            if mf:
                consts[fn_name] = _normalize_format_placeholders(mf.group(1))
                continue
            pieces: List[str] = []
            for part in re.split(r"\s*\+\s*", ret_expr):
                p = part.strip()
                if p.startswith('"') and p.endswith('"') and len(p) >= 2:
                    pieces.append(p[1:-1])
                elif p in consts:
                    pieces.append(consts[p])
            if pieces:
                consts[fn_name] = "".join(pieces)
        for m in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*:?=\s*fmt\.Sprintf\(\s*"([^"\n]{2,100})"', text):
            consts[m.group(1)] = _normalize_format_placeholders(m.group(2))
        for m in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*:?=\s*([A-Za-z_][A-Za-z0-9_]*)\s*\+', text):
            if m.group(2) in consts:
                consts[m.group(1)] = consts[m.group(2)]
    elif ext == ".php":
        for m in RE_PHP_STR_CONST.finditer(text):
            name = m.group(1) or m.group(2)
            if name:
                consts[name] = m.group(3)
        for m in re.finditer(r'(\$[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:self::|static::)?([A-Z][A-Z0-9_]+)\s*\.', text):
            if m.group(2) in consts:
                consts[m.group(1)] = consts[m.group(2)]
    elif ext == ".py":
        for line in text.splitlines():
            m = RE_PY_STR_CONST.match(line)
            if m:
                vname, is_f, val = m.group(1), bool(m.group(2)), m.group(3)
                if is_f:
                    def _sub(mv: re.Match[str]) -> str:
                        return consts.get(mv.group(1), "{var}")

                    val = _normalize_format_placeholders(re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _sub, val))
                consts[vname] = val
    return consts


def _extract_table_refs_from_file(
    repo: str,
    rel_file: str,
    ext: str,
    lines: List[str],
    core_tables: Set[str],
    preserve_schema_prefixes: Sequence[str] = (),
) -> List[Tuple[str, str, int, str, str, str]]:
    out: List[Tuple[str, str, int, str, str, str]] = []
    seen_per_line: Set[Tuple[int, str, str]] = set()
    sql_pair_counts: Dict[Tuple[str, str], int] = {}
    is_sql_file = ext == ".sql"

    def add(line_no: int, table: Optional[str], mode: str, line: str) -> None:
        if not table:
            return
        key = (line_no, table, mode)
        if key in seen_per_line:
            return
        if is_sql_file:
            pair = (table, mode)
            cnt = sql_pair_counts.get(pair, 0)
            if cnt >= 3:
                return
            sql_pair_counts[pair] = cnt + 1
        seen_per_line.add(key)
        out.append((repo, rel_file, line_no, table, mode, _clean_snippet(line)))

    is_xml = ext == ".xml"
    is_java = ext == ".java"
    is_go = ext == ".go"
    is_php = ext == ".php"
    is_py = ext == ".py"

    in_xml_tag = ""
    n_lines = len(lines)

    for idx, line in enumerate(lines):
        line_no = idx + 1
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("//", "*", "/*", "#", "<!--")):
            continue

        if is_xml:
            low = stripped.lower()
            if "<insert" in low:
                in_xml_tag = "insert"
            elif "<update" in low:
                in_xml_tag = "update"
            elif "<delete" in low:
                in_xml_tag = "delete"
            elif "<select" in low:
                in_xml_tag = "select"
            elif any(c in low for c in ("</insert>", "</update>", "</delete>", "</select>")):
                in_xml_tag = ""

        # Java @TableName (MyBatis-Plus) & @Table (JPA)
        if is_java:
            if "@TableName" in line:
                m = RE_JAVA_TABLENAME.search(line)
                if m:
                    add(line_no, normalize_table_name(None, m.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            elif "@Table(" in line:
                m = RE_JAVA_JPA_TABLE.search(line)
                if m:
                    add(line_no, normalize_table_name(None, m.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)

        # Go TableName() / GORM .Table(...)
        if is_go:
            if "TableName()" in line and RE_GO_TABLENAME_FUNC.search(line):
                window = "\n".join(lines[idx : min(n_lines, idx + 4)])
                mr = RE_GO_RETURN_STR.search(window)
                if mr:
                    add(line_no, normalize_table_name(None, mr.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            if ".Table(" in line:
                for m in RE_GO_GORM_TABLE.finditer(line):
                    t = normalize_table_name(None, m.group(1), preserve_schema_prefixes)
                    if t:
                        win = " ".join(lines[idx : min(n_lines, idx + 5)])
                        if re.search(r"\.(?:Create|Save)\s*\(", win):
                            mode = "WRITE_INSERT"
                        elif re.search(r"\.(?:Updates?|UpdateColumn|UpdateColumns)\s*\(", win):
                            mode = "WRITE_UPDATE"
                        elif re.search(r"\.Delete\s*\(", win):
                            mode = "WRITE_DELETE"
                        else:
                            mode = "READ"
                        add(line_no, t, mode, line)

        # PHP protected $_table / Db::table / ->table
        if is_php:
            mp = RE_PHP_TABLE_PROP.search(line)
            if mp:
                add(line_no, normalize_table_name(None, mp.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            if "table(" in line.lower() or "db::name(" in line.lower():
                for m in RE_PHP_DB_TABLE.finditer(line):
                    t = normalize_table_name(None, m.group(1), preserve_schema_prefixes)
                    if t:
                        win = " ".join(lines[idx : min(n_lines, idx + 6)])
                        if re.search(r"->(?:insert|insertGetId|insertAll|save|saveAll)\s*\(", win):
                            mode = "WRITE_INSERT"
                        elif re.search(r"->(?:update|inc|dec|setInc|setDec|setField)\s*\(", win):
                            mode = "WRITE_UPDATE"
                        elif re.search(r"->delete\s*\(", win):
                            mode = "WRITE_DELETE"
                        else:
                            mode = "READ"
                        add(line_no, t, mode, line)

        # Python SQLAlchemy (__tablename__ / Table(...)) & Django (db_table)
        if is_py:
            if "__tablename__" in line:
                ms = RE_PY_SQLALCHEMY_TABLENAME.search(line)
                if ms:
                    add(line_no, normalize_table_name(None, ms.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            elif "Table(" in line:
                ms = RE_PY_SQLALCHEMY_TABLE.search(line)
                if ms:
                    add(line_no, normalize_table_name(None, ms.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            elif "db_table" in line:
                md = RE_PY_DJANGO_DB_TABLE.search(line)
                if md:
                    add(line_no, normalize_table_name(None, md.group(1), preserve_schema_prefixes), "ORM_ENTITY", line)
            # Skip Python `from pkg import ...` before generic SQL regex
            if re.match(r"^\s*from\s+[a-zA-Z0-9_.]+\s+import\b", line):
                continue

        # SQL DML checks
        upper = line.upper()
        if "INTO" in upper and ("INSERT" in upper or "REPLACE" in upper):
            matched_ins = False
            for m in RE_SQL_INSERT.finditer(line):
                add(line_no, normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes), "WRITE_INSERT", line)
                matched_ins = True
            if is_xml and not matched_ins and idx + 1 < n_lines:
                comb = stripped + " " + lines[idx + 1].strip()
                for m in RE_SQL_INSERT.finditer(comb):
                    add(line_no, normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes), "WRITE_INSERT", comb)

        if "UPDATE" in upper and not upper.startswith("PUBLIC ") and not upper.startswith("PRIVATE "):
            pat = RE_SQL_UPDATE_XML if (is_xml and in_xml_tag == "update") else RE_SQL_UPDATE
            matched_upd = False
            for m in pat.finditer(line):
                t = normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes)
                if t and (not is_xml or t in core_tables or "_" in t or "." in t or "`" in line or "SET" in upper or not core_tables):
                    add(line_no, t, "WRITE_UPDATE", line)
                    matched_upd = True
            if is_xml and not matched_upd and stripped.upper() in ("UPDATE", "UPDATE IGNORE", "UPDATE LOW_PRIORITY") and idx + 1 < n_lines:
                nxt = lines[idx + 1].strip()
                if nxt and not nxt.startswith("<"):
                    comb = stripped + " " + nxt
                    for m in RE_SQL_UPDATE_XML.finditer(comb):
                        t = normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes)
                        if t and (t in core_tables or "_" in t or "." in t or "`" in comb or not core_tables):
                            add(line_no, t, "WRITE_UPDATE", comb)

        if "DELETE" in upper and "FROM" in upper:
            matched_del = False
            for m in RE_SQL_DELETE.finditer(line):
                add(line_no, normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes), "WRITE_DELETE", line)
                matched_del = True
            if is_xml and not matched_del and idx + 1 < n_lines:
                comb = stripped + " " + lines[idx + 1].strip()
                for m in RE_SQL_DELETE.finditer(comb):
                    add(line_no, normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes), "WRITE_DELETE", comb)

        if "FROM" in upper or "JOIN" in upper:
            has_sql_ctx = (
                is_xml
                or ext == ".sql"
                or any(k in upper for k in ("SELECT ", "JOIN ", "WHERE ", "INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FROM `", "DELETE "))
            )
            if has_sql_ctx:
                for m in RE_SQL_FROM_JOIN.finditer(line):
                    t = normalize_table_name(m.group(1), m.group(2), preserve_schema_prefixes)
                    if t and (line_no, t, "WRITE_DELETE") not in seen_per_line:
                        if is_java or is_go or is_php or is_py:
                            if t in core_tables or "_" in t or "." in t or "`" in line or not core_tables:
                                add(line_no, t, "READ", line)
                        else:
                            add(line_no, t, "READ", line)

    return out


# --- ORM Entity Mapping & WRITE_ORM Promotion ---

RE_JAVA_CLASS_DECL = re.compile(r"\b(?:class|record)\s+([A-Z][A-Za-z0-9_]*)")
RE_JAVA_MAPPER_EXTENDS = re.compile(
    r"\b(?:interface|class)\s+([A-Z][A-Za-z0-9_]*)\s+extends\s+(?:BaseMapperX?|MPJBaseMapper|IService|IBaseAccessor|JpaRepository|CrudRepository)\s*<\s*([A-Z][A-Za-z0-9_]*)"
)
RE_JAVA_SERVICE_IMPL_EXTENDS = re.compile(
    r"\bclass\s+([A-Z][A-Za-z0-9_]*)\s+extends\s+(?:ServiceImpl|BaseAccessorImpl|MPJBaseServiceImpl)\s*<\s*([A-Z][A-Za-z0-9_]*)\s*,\s*([A-Z][A-Za-z0-9_]*)\s*>"
)
RE_JAVA_FIELD_DECL = re.compile(
    r"\b([A-Z][A-Za-z0-9_]*(?:Mapper|Service|Accessor|Dao|Repository))\s+([a-z_][A-Za-z0-9_]*)\s*[;,=)]"
)
RE_JAVA_ORM_WRITE_CALL = re.compile(
    r"\b([a-zA-Z_][A-Za-z0-9_]*)\.(updateById|updateBatchById|update|save|saveAll|saveAndFlush|saveBatch|saveOrUpdate|saveOrUpdateBatch|insert|insertBatch|deleteById|deleteBatchIds|delete|removeById|removeByIds|remove|lambdaUpdate)\s*\("
)
RE_JAVA_BARE_ORM_WRITE = re.compile(
    r"(?:this\.|baseMapper\.|^\s*)(updateById|updateBatchById|save|saveBatch|saveOrUpdate|saveOrUpdateBatch|insert|insertBatch|removeById|removeByIds|lambdaUpdate)\s*\("
)
RE_JAVA_LAMBDA_UPDATE_ENTITY = re.compile(
    r"(?:Wrappers\.lambdaUpdate\s*\(\s*([A-Z][A-Za-z0-9_]*)\.class|new\s+(?:LambdaUpdateWrapper|UpdateWrapper)\s*<\s*([A-Z][A-Za-z0-9_]*)\s*>)"
)
RE_GO_TABLENAME_RECEIVER = re.compile(
    r"func\s*\(\s*(?:[a-zA-Z_][a-zA-Z0-9_]*\s+)?\*?\s*([A-Z][A-Za-z0-9_]*)\s*\)\s*TableName\s*\(\s*\)\s*string"
)
RE_GO_MODEL_STRUCT = re.compile(
    r"\.Model\s*\(\s*&?(?:[a-zA-Z0-9_]+\.)?([A-Z][A-Za-z0-9_]*)\s*(?:\{|\))"
)
RE_GO_WRITE_CALL = re.compile(
    r"\.(Create|Save|Updates?|UpdateColumn|UpdateColumns|Delete)\s*\("
)
RE_GO_DIRECT_STRUCT_WRITE = re.compile(
    r"\.(?:Create|Save|Updates?|Delete)\s*\(\s*&?(?:[a-zA-Z0-9_]+\.)?([A-Z][A-Za-z0-9_]*)\s*\{"
)
RE_GO_VAR_TYPE = re.compile(
    r"\b([a-z][a-zA-Z0-9_]*)\s+(?:\[\])?\*?(?:[a-zA-Z0-9_]+\.)?([A-Z][A-Za-z0-9_]*)\b"
)
RE_GO_VAR_DECL = re.compile(
    r"\bvar\s+([a-z][a-zA-Z0-9_]*)\s+(?:\[\])?\*?(?:[a-zA-Z0-9_]+\.)?([A-Z][A-Za-z0-9_]*)\b"
)
RE_GO_SHORT_STRUCT_DECL = re.compile(
    r"\b([a-z][a-zA-Z0-9_]*)\s*:=\s*&?(?:[a-zA-Z0-9_]+\.)?([A-Z][A-Za-z0-9_]*)\s*\{"
)
RE_PHP_NAMESPACE = re.compile(r"^\s*namespace\s+([A-Za-z0-9_\\]+)\s*;", re.M)
RE_PHP_USE_STMT = re.compile(
    r"^\s*use\s+\\?([A-Za-z_][A-Za-z0-9_\\]*)(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?\s*;",
    re.M,
)
RE_PHP_CLASS_DECL = re.compile(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)")
RE_PHP_NEW_WRITE = re.compile(
    r"\(\s*new\s+(\\?[A-Za-z_][A-Za-z0-9_\\]*)\s*\(\s*\)\s*\)\s*->\s*(?:insert|insertGetId|insertAll|save|saveAll|update|delete|inc|dec|setInc|setDec|setField)\s*\("
)
RE_PHP_STATIC_WRITE = re.compile(
    r"(\\?[A-Za-z_][A-Za-z0-9_\\]*)::(?:create|update|destroy)\s*\("
)
RE_PHP_VAR_NEW = re.compile(r"(\$[a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*new\s+(\\?[A-Za-z_][A-Za-z0-9_\\]*)\s*\(")
RE_PHP_VAR_WRITE = re.compile(
    r"(\$[a-zA-Z_][a-zA-Z0-9_]*|\$this)\s*->\s*(?:insert|insertGetId|insertAll|save|saveAll|update|delete|inc|dec|setInc|setDec|setField)\s*\("
)
RE_PY_DJANGO_WRITE = re.compile(
    r"\b([A-Z][A-Za-z0-9_]*)\.objects\.(?:create|update_or_create|get_or_create|bulk_create|bulk_update|filter\([^)]*\)\.(?:update|delete)|update|delete)\s*\("
)
RE_PY_SA_WRITE = re.compile(
    r"\b(?:(?:insert|update|delete)\s*\(\s*([A-Z][A-Za-z0-9_]*)\s*\)|(?:session|db|db\.session)\.(?:add|merge|delete)\s*\(\s*([A-Z][A-Za-z0-9_]*)\s*\()"
)
RE_PY_SA_QUERY_WRITE = re.compile(
    r"\.query\s*\(\s*([A-Z][A-Za-z0-9_]*)\s*\).*?\.(?:update|delete)\s*\("
)
RE_PY_VAR_CTOR = re.compile(
    r"^\s*([a-z_][a-zA-Z0-9_]*)\s*=\s*([A-Z][A-Za-z0-9_]*)\s*\("
)
RE_PY_VAR_SAVE = re.compile(
    r"\b(?:([a-z_][a-zA-Z0-9_]*)\.(?:save|delete)\s*\(|(?:session|db|db\.session)\.(?:add|merge|delete)\s*\(\s*([a-z_][a-zA-Z0-9_]*)\s*\))"
)

GENERIC_JAVA_SVC_NAMES: Set[str] = {
    "EntityService", "BaseService", "InnerService", "CommonService", "ServiceImpl",
    "entityservice", "baseservice", "innerservice", "commonservice", "serviceimpl",
}


def _put_unique(mapping: Dict[str, str], ambiguous: Set[str], key: str, val: str) -> None:
    if not key or key in ambiguous:
        return
    prev = mapping.get(key)
    if prev is None:
        mapping[key] = val
    elif prev != val:
        mapping.pop(key, None)
        ambiguous.add(key)


def _camel_to_snake(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def _strip_entity_suffix(name: str) -> str:
    for suf in (
        "AccessorImpl", "ServiceImpl", "Repository", "Accessor", "Service",
        "Mapper", "Entity", "Model", "Dao", "DO", "PO", "Po", "Do",
    ):
        if name.endswith(suf) and len(name) > len(suf) + 2:
            return name[: -len(suf)]
    return name


def _collect_orm_mappings_from_file(
    ext: str,
    text: str,
    lines: List[str],
    entity_to_table: Dict[str, str],
    type_to_entity: Dict[str, str],
    ambiguous_entities: Set[str],
    ambiguous_types: Set[str],
    php_fqn_to_table: Dict[str, str],
    preserve_schema_prefixes: Sequence[str] = (),
) -> None:
    n_lines = len(lines)
    if ext == ".java":
        if "@TableName" in text or "@Table(" in text:
            for idx, line in enumerate(lines):
                m = None
                if "@TableName" in line:
                    m = RE_JAVA_TABLENAME.search(line)
                elif "@Table(" in line:
                    m = RE_JAVA_JPA_TABLE.search(line)
                if m:
                    tbl = normalize_table_name(None, m.group(1), preserve_schema_prefixes)
                    if tbl:
                        win = "\n".join(lines[idx : min(n_lines, idx + 8)])
                        mc = RE_JAVA_CLASS_DECL.search(win)
                        if mc:
                            cls = mc.group(1)
                            _put_unique(entity_to_table, ambiguous_entities, cls, tbl)
                            _put_unique(entity_to_table, ambiguous_entities, cls.lower(), tbl)
                            stem = _strip_entity_suffix(cls).lower()
                            if stem:
                                _put_unique(entity_to_table, ambiguous_entities, stem, tbl)
        for m in RE_JAVA_MAPPER_EXTENDS.finditer(text):
            cls, ent = m.group(1), m.group(2)
            if cls not in GENERIC_JAVA_SVC_NAMES:
                _put_unique(type_to_entity, ambiguous_types, cls, ent)
                _put_unique(type_to_entity, ambiguous_types, cls.lower(), ent)
        for m in RE_JAVA_SERVICE_IMPL_EXTENDS.finditer(text):
            svc, mapper, ent = m.group(1), m.group(2), m.group(3)
            if svc not in GENERIC_JAVA_SVC_NAMES:
                _put_unique(type_to_entity, ambiguous_types, svc, ent)
                _put_unique(type_to_entity, ambiguous_types, svc.lower(), ent)
            if mapper and mapper not in GENERIC_JAVA_SVC_NAMES:
                _put_unique(type_to_entity, ambiguous_types, mapper, ent)
                _put_unique(type_to_entity, ambiguous_types, mapper.lower(), ent)
    elif ext == ".go":
        if "TableName()" in text:
            for idx, line in enumerate(lines):
                if "TableName()" in line:
                    mr_recv = RE_GO_TABLENAME_RECEIVER.search(line)
                    if mr_recv:
                        win = "\n".join(lines[idx : min(n_lines, idx + 4)])
                        mr = RE_GO_RETURN_STR.search(win)
                        if mr:
                            tbl = normalize_table_name(None, mr.group(1), preserve_schema_prefixes)
                            if tbl:
                                st = mr_recv.group(1)
                                _put_unique(entity_to_table, ambiguous_entities, st, tbl)
                                _put_unique(entity_to_table, ambiguous_entities, st.lower(), tbl)
    elif ext == ".php":
        mp = RE_PHP_TABLE_PROP.search(text)
        if mp:
            tbl = normalize_table_name(None, mp.group(1), preserve_schema_prefixes)
            if tbl:
                mc = RE_PHP_CLASS_DECL.search(text)
                if mc:
                    cls = mc.group(1)
                    m_ns = RE_PHP_NAMESPACE.search(text)
                    ns = m_ns.group(1).strip("\\") if m_ns else ""
                    fqn = f"{ns}\\{cls}" if ns else cls
                    php_fqn_to_table[fqn.lower()] = tbl
                    _put_unique(entity_to_table, ambiguous_entities, cls, tbl)
                    _put_unique(entity_to_table, ambiguous_entities, cls.lower(), tbl)
    elif ext == ".py":
        current_cls = ""
        current_indent = -1
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip())
            mc = RE_PY_CLASS_DECL.match(line)
            if mc:
                cname = mc.group(1)
                bases = mc.group(2) or ""
                if cname != "Meta":
                    current_cls = cname
                    current_indent = indent
                    # Django Model default table fallback if no explicit db_table is found later
                    if "models.Model" in bases:
                        cand = _camel_to_snake(_strip_entity_suffix(cname))
                        tbl = normalize_table_name(None, cand, preserve_schema_prefixes)
                        if tbl and cname not in entity_to_table:
                            _put_unique(entity_to_table, ambiguous_entities, cname, tbl)
                            _put_unique(entity_to_table, ambiguous_entities, cname.lower(), tbl)
                continue
            if current_cls and indent <= current_indent:
                current_cls = ""
                current_indent = -1
            if current_cls:
                ms = RE_PY_SQLALCHEMY_TABLENAME.match(line)
                if ms:
                    tbl = normalize_table_name(None, ms.group(1), preserve_schema_prefixes)
                    if tbl:
                        entity_to_table[current_cls] = tbl
                        entity_to_table[current_cls.lower()] = tbl
                md = RE_PY_DJANGO_DB_TABLE.match(line)
                if md:
                    tbl = normalize_table_name(None, md.group(1), preserve_schema_prefixes)
                    if tbl:
                        entity_to_table[current_cls] = tbl
                        entity_to_table[current_cls.lower()] = tbl


def _resolve_type_to_table(
    sym: str,
    entity_to_table: Dict[str, str],
    type_to_entity: Dict[str, str],
    local_svc_to_table: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    if not sym:
        return None
    s = sym.strip().split("\\")[-1].split(".")[-1]
    sl = s.lower()
    if local_svc_to_table:
        if s in local_svc_to_table:
            return local_svc_to_table[s]
        if sl in local_svc_to_table:
            return local_svc_to_table[sl]
    if s in entity_to_table:
        return entity_to_table[s]
    if sl in entity_to_table:
        return entity_to_table[sl]
    ent = type_to_entity.get(s) or type_to_entity.get(sl)
    if ent:
        t = entity_to_table.get(ent) or entity_to_table.get(ent.lower())
        if t:
            return t
    stem = _strip_entity_suffix(s)
    if stem != s:
        if stem in entity_to_table:
            return entity_to_table[stem]
        if stem.lower() in entity_to_table:
            return entity_to_table[stem.lower()]
        if stem.startswith("I") and len(stem) > 3 and stem[1].isupper():
            st2 = stem[1:]
            if st2 in entity_to_table:
                return entity_to_table[st2]
            if st2.lower() in entity_to_table:
                return entity_to_table[st2.lower()]
    return None


def _resolve_php_class_to_table(
    raw_cls: str,
    file_ns: str,
    use_map: Dict[str, str],
    php_fqn_to_table: Dict[str, str],
    entity_to_table: Dict[str, str],
) -> Optional[str]:
    if not raw_cls:
        return None
    c = raw_cls.strip()
    if c.startswith("\\"):
        fqn = c.lstrip("\\").lower()
        if fqn in php_fqn_to_table:
            return php_fqn_to_table[fqn]
        short = fqn.split("\\")[-1]
        return entity_to_table.get(short)
    if "\\" in c:
        cl = c.lower()
        if cl in php_fqn_to_table:
            return php_fqn_to_table[cl]
        if file_ns:
            rel_fqn = f"{file_ns.lower()}\\{cl}"
            if rel_fqn in php_fqn_to_table:
                return php_fqn_to_table[rel_fqn]
        return None
    cl = c.lower()
    if cl in use_map:
        return php_fqn_to_table.get(use_map[cl])
    if file_ns:
        same_ns = f"{file_ns.lower()}\\{cl}"
        if same_ns in php_fqn_to_table:
            return php_fqn_to_table[same_ns]
    return entity_to_table.get(c) or entity_to_table.get(cl)


def _extract_orm_writes_from_file(
    repo: str,
    rel_file: str,
    ext: str,
    text: str,
    lines: List[str],
    entity_to_table: Dict[str, str],
    type_to_entity: Dict[str, str],
    php_fqn_to_table: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, str, int, str, str, str]]:
    if not entity_to_table and not php_fqn_to_table:
        return []
    out: List[Tuple[str, str, int, str, str, str]] = []
    seen_per_file_table: Dict[str, int] = {}
    seen_line: Set[Tuple[int, str]] = set()
    n_lines = len(lines)

    def add_write(line_no: int, tbl: Optional[str], line: str) -> None:
        if not tbl:
            return
        if (line_no, tbl) in seen_line:
            return
        cnt = seen_per_file_table.get(tbl, 0)
        if cnt >= 6:
            return
        seen_line.add((line_no, tbl))
        seen_per_file_table[tbl] = cnt + 1
        out.append((repo, rel_file, line_no, tbl, "WRITE_ORM", _clean_snippet(line)))

    if ext == ".java":
        var_types: Dict[str, str] = {}
        for m in RE_JAVA_FIELD_DECL.finditer(text):
            var_types[m.group(2)] = m.group(1)
        local_svc_to_table: Dict[str, str] = {}
        self_tables: List[str] = []
        for ms in RE_JAVA_SERVICE_IMPL_EXTENDS.finditer(text):
            t_loc = _resolve_type_to_table(ms.group(3), entity_to_table, type_to_entity)
            if t_loc:
                self_tables.append(t_loc)
                local_svc_to_table[ms.group(1)] = t_loc
                local_svc_to_table[ms.group(1).lower()] = t_loc
                if ms.group(2):
                    local_svc_to_table[ms.group(2)] = t_loc
                    local_svc_to_table[ms.group(2).lower()] = t_loc
        uniq_self = list(dict.fromkeys(self_tables))
        self_table: Optional[str] = uniq_self[0] if len(uniq_self) == 1 else None

        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "/*")):
                continue
            if "Update" in line and ("Wrappers" in line or "UpdateWrapper" in line):
                for ml in RE_JAVA_LAMBDA_UPDATE_ENTITY.finditer(line):
                    cls = ml.group(1) or ml.group(2)
                    tbl = _resolve_type_to_table(cls, entity_to_table, type_to_entity, local_svc_to_table)
                    add_write(line_no, tbl, line)
            for mc in RE_JAVA_ORM_WRITE_CALL.finditer(line):
                var_name = mc.group(1)
                if var_name in ("this", "baseMapper"):
                    add_write(line_no, self_table, line)
                    continue
                decl_type = var_types.get(var_name)
                tbl = _resolve_type_to_table(decl_type or var_name, entity_to_table, type_to_entity, local_svc_to_table)
                if tbl:
                    add_write(line_no, tbl, line)
            if self_table and RE_JAVA_BARE_ORM_WRITE.search(line):
                add_write(line_no, self_table, line)

    elif ext == ".go":
        go_var_types: Dict[str, str] = {}
        recent_model_end_idx = -1
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            if re.match(r"^func\b", stripped):
                go_var_types = {}
                recent_model_end_idx = -1
                sig_parts = [line]
                if "{" not in line:
                    for j in range(idx + 1, min(n_lines, idx + 8)):
                        sig_parts.append(lines[j])
                        if "{" in lines[j]:
                            break
                sig_txt = " ".join(sig_parts).split("{", 1)[0]
                for mv in RE_GO_VAR_TYPE.finditer(sig_txt):
                    st = mv.group(2)
                    if st in entity_to_table:
                        go_var_types[mv.group(1)] = st
            else:
                for mv in RE_GO_VAR_DECL.finditer(line):
                    st = mv.group(2)
                    if st in entity_to_table:
                        go_var_types[mv.group(1)] = st
                for mv in RE_GO_SHORT_STRUCT_DECL.finditer(line):
                    st = mv.group(2)
                    if st in entity_to_table:
                        go_var_types[mv.group(1)] = st

            line_matched_write = False
            if ".Model(" in line:
                for mm in RE_GO_MODEL_STRUCT.finditer(line):
                    tbl = entity_to_table.get(mm.group(1))
                    if tbl:
                        win = " ".join(lines[idx : min(n_lines, idx + 5)])
                        if RE_GO_WRITE_CALL.search(win):
                            add_write(line_no, tbl, line)
                            line_matched_write = True
                            recent_model_end_idx = idx + 4
            if RE_GO_WRITE_CALL.search(line):
                for md in RE_GO_DIRECT_STRUCT_WRITE.finditer(line):
                    t_dir = entity_to_table.get(md.group(1))
                    if t_dir:
                        add_write(line_no, t_dir, line)
                        line_matched_write = True
                if not line_matched_write and idx > recent_model_end_idx:
                    m_arg = re.search(
                        r"\.(?:Create|Save|Updates?|Delete)\s*\(\s*&?([a-z][a-zA-Z0-9_]*)(?:\.([A-Z][A-Za-z0-9_]*))?\s*(?:\)|,)",
                        line,
                    )
                    if m_arg:
                        field_sym = m_arg.group(2)
                        if field_sym:
                            t_fld = entity_to_table.get(field_sym) or entity_to_table.get(field_sym.lower())
                            if t_fld:
                                add_write(line_no, t_fld, line)
                        else:
                            vtype = go_var_types.get(m_arg.group(1))
                            if vtype:
                                add_write(line_no, entity_to_table.get(vtype), line)

    elif ext == ".php":
        fqn_map = php_fqn_to_table or {}
        m_ns = RE_PHP_NAMESPACE.search(text)
        file_ns = m_ns.group(1).strip("\\") if m_ns else ""
        use_map: Dict[str, str] = {}
        for mu in RE_PHP_USE_STMT.finditer(text):
            fqn_imp = mu.group(1).strip("\\").lower()
            alias = (mu.group(2) or fqn_imp.split("\\")[-1]).lower()
            use_map[alias] = fqn_imp

        self_table = None
        mc_cls = RE_PHP_CLASS_DECL.search(text)
        if mc_cls:
            self_cls = mc_cls.group(1)
            self_fqn = f"{file_ns}\\{self_cls}".lower() if file_ns else self_cls.lower()
            self_table = fqn_map.get(self_fqn) or entity_to_table.get(self_cls)

        php_vars: Dict[str, str] = {}
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "#")):
                continue
            if re.search(r"\bfunction\s+[a-zA-Z_]", stripped):
                php_vars = {}
            for mv in RE_PHP_VAR_NEW.finditer(line):
                php_vars[mv.group(1)] = mv.group(2)
            if "new " in line and "->" in line:
                for mn in RE_PHP_NEW_WRITE.finditer(line):
                    add_write(
                        line_no,
                        _resolve_php_class_to_table(mn.group(1), file_ns, use_map, fqn_map, entity_to_table),
                        line,
                    )
            if "::" in line:
                for ms in RE_PHP_STATIC_WRITE.finditer(line):
                    add_write(
                        line_no,
                        _resolve_php_class_to_table(ms.group(1), file_ns, use_map, fqn_map, entity_to_table),
                        line,
                    )
            if "->" in line:
                for mw in RE_PHP_VAR_WRITE.finditer(line):
                    v = mw.group(1)
                    if v == "$this":
                        add_write(line_no, self_table, line)
                    elif v in php_vars:
                        add_write(
                            line_no,
                            _resolve_php_class_to_table(php_vars[v], file_ns, use_map, fqn_map, entity_to_table),
                            line,
                        )

    elif ext == ".py":
        py_vars: Dict[str, str] = {}
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if re.match(r"^(?:async\s+)?def\s+", stripped):
                py_vars = {}
                continue
            mc = RE_PY_VAR_CTOR.match(line)
            if mc and mc.group(2) in entity_to_table:
                py_vars[mc.group(1)] = mc.group(2)
            if ".objects." in line:
                for md in RE_PY_DJANGO_WRITE.finditer(line):
                    add_write(line_no, entity_to_table.get(md.group(1)), line)
            for ms in RE_PY_SA_WRITE.finditer(line):
                cls = ms.group(1) or ms.group(2)
                if cls:
                    add_write(line_no, entity_to_table.get(cls), line)
            if ".query(" in line:
                for mq in RE_PY_SA_QUERY_WRITE.finditer(line):
                    add_write(line_no, entity_to_table.get(mq.group(1)), line)
            for mv in RE_PY_VAR_SAVE.finditer(line):
                vname = mv.group(1) or mv.group(2)
                if vname and vname in py_vars:
                    add_write(line_no, entity_to_table.get(py_vars[vname]), line)

    return out


def _extract_locks_from_file(
    repo: str,
    rel_file: str,
    ext: str,
    lines: List[str],
    file_consts: Dict[str, str],
    repo_consts: Dict[str, str],
    entity_to_table: Optional[Dict[str, str]] = None,
    preserve_schema_prefixes: Sequence[str] = (),
) -> List[Tuple[str, str, int, str, str, str]]:
    out: List[Tuple[str, str, int, str, str, str]] = []
    seen: Set[Tuple[int, str, str]] = set()
    ent_map = entity_to_table or {}

    def add(line_no: int, lock_key: str, protocol: str, line: str) -> None:
        lk = lock_key.strip()
        if not lk:
            return
        if protocol != "db_for_update" and lk.lower() in BARE_NOISE_LOCK_KEYS:
            return
        key = (line_no, lk, protocol)
        if key in seen:
            return
        seen.add(key)
        out.append((repo, rel_file, line_no, lk, protocol, _clean_snippet(line)))

    for idx, line in enumerate(lines):
        line_no = idx + 1
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "*", "/*", "#", "<!--")):
            continue

        # Redisson & Redis wrappers (Java)
        if ext == ".java":
            if any(
                k in line
                for k in ("getLock(", "getFairLock(", "getReadWriteLock(", "getSpinLock(", "getMultiLock(")
            ):
                for m in RE_REDISSON_LOCK_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    first_arg = args[0] if args else raw_arg
                    lk = _resolve_lock_expr(first_arg, file_consts, repo_consts)
                    add(line_no, lk, "redisson_hash", line)
            if "Lock(" in line and "@" in line:
                for m in RE_REDIS_LOCK_ANN_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 4)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    if "LockModeType" in raw_arg:
                        if "PESSIMISTIC_WRITE" in raw_arg:
                            add(line_no, "sql:FOR_UPDATE", "db_for_update", line)
                        continue
                    m_attr = re.search(r'\b(?:key|name|value)\s*=\s*([^,)]+)', raw_arg)
                    target_expr = m_attr.group(1).strip() if m_attr else raw_arg
                    lk = _resolve_lock_expr(target_expr, file_consts, repo_consts)
                    add(line_no, lk, "redisson_hash", line)
            if "setIfAbsent(" in line or ".setNX(" in line or ".setNx(" in line:
                for m in RE_JAVA_SETIFABSENT_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    if args:
                        lk = _resolve_lock_expr(args[0], file_consts, repo_consts)
                        add(line_no, lk, "redis_string_setnx", line)
            if ".tryLock(" in line:
                for m in RE_JAVA_REDIS_TRYLOCK_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    if args:
                        lk = _resolve_lock_expr(args[0], file_consts, repo_consts)
                        add(line_no, lk, "redis_string_setnx", line)

        # Go SetNX
        elif ext == ".go":
            if "SetNX(" in line or "SetArgs(" in line:
                for m in RE_GO_SETNX_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    if args:
                        key_arg = args[1] if (len(args) >= 2 and ("ctx" in args[0].lower() or "context" in args[0].lower() or "background" in args[0].lower())) else args[0]
                        lk = _resolve_lock_expr(key_arg, file_consts, repo_consts)
                        add(line_no, lk, "redis_string_setnx", line)

        # PHP setnx / set(..., ['nx', ...])
        elif ext == ".php":
            low = line.lower()
            if "setnx(" in low:
                for m in RE_PHP_SETNX_CALL.finditer(line):
                    raw_arg = _extract_balanced_parens(line, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    if args:
                        lk = _resolve_lock_expr(args[0], file_consts, repo_consts)
                        add(line_no, lk, "redis_string_setnx", line)
            elif "->set(" in low and "nx" in low:
                for m in RE_PHP_SET_CALL.finditer(line):
                    raw_arg = _extract_balanced_parens(line, m.end() - 1)
                    if re.search(r"['\"]nx['\"]", raw_arg, re.IGNORECASE):
                        args = _split_top_level_args(raw_arg)
                        if args:
                            lk = _resolve_lock_expr(args[0], file_consts, repo_consts)
                            add(line_no, lk, "redis_string_setnx", line)

        # Python Redis set(..., nx=True) / setnx(...) / lock(...)
        elif ext == ".py":
            if ".set(" in line or ".setnx(" in line:
                for m in RE_PY_REDIS_SET_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    is_setnx = m.group(0).startswith(".setnx")
                    if is_setnx or re.search(r"\bnx\s*=\s*True\b", raw_arg):
                        args = _split_top_level_args(raw_arg)
                        if args:
                            first = re.sub(r"^(?:name|key)\s*=\s*", "", args[0]).strip()
                            lk = _resolve_lock_expr(first, file_consts, repo_consts)
                            add(line_no, lk, "redis_string_setnx", line)
            if ".lock(" in line:
                for m in RE_PY_REDIS_LOCK_CALL.finditer(line):
                    joined = line if ")" in line[m.end() :] else (line + " " + " ".join(lines[idx + 1 : min(len(lines), idx + 3)]))
                    raw_arg = _extract_balanced_parens(joined, m.end() - 1)
                    args = _split_top_level_args(raw_arg)
                    if args:
                        first = re.sub(r"^(?:name|key)\s*=\s*", "", args[0]).strip()
                        lk = _resolve_lock_expr(first, file_consts, repo_consts)
                        add(line_no, lk, "redis_string_setnx", line)

        # Lua locks
        if "redis.call" in line and RE_LUA_LOCK.search(line):
            add(line_no, "lua:set_nx", "redis_lua", line)

        # DB FOR UPDATE
        if "update" in line.lower() and RE_FOR_UPDATE.search(line):
            ctx = " ".join(lines[max(0, idx - 8) : idx + 1])
            mt = RE_SQL_FROM_JOIN.search(ctx)
            tbl = normalize_table_name(mt.group(1), mt.group(2), preserve_schema_prefixes) if mt else None
            if not tbl and ext == ".java":
                for me in re.finditer(
                    r"(?:\b([A-Z][A-Za-z0-9_]+)::|LambdaQueryWrapper<\s*([A-Z][A-Za-z0-9_]+)\s*>|lambdaQuery\(\s*([A-Z][A-Za-z0-9_]+)\.class)",
                    ctx,
                ):
                    cls = me.group(1) or me.group(2) or me.group(3)
                    tbl = ent_map.get(cls) or ent_map.get(cls.lower())
                    if not tbl:
                        cand = _camel_to_snake(_strip_entity_suffix(cls))
                        if "_" in cand:
                            tbl = cand
                    if tbl:
                        break
            if not tbl and ext == ".py":
                for me in re.finditer(r"(?:\b([A-Z][A-Za-z0-9_]+)\.objects\.|\.query\s*\(\s*([A-Z][A-Za-z0-9_]+)\s*\)|select\s*\(\s*([A-Z][A-Za-z0-9_]+)\s*\))", ctx):
                    cls = me.group(1) or me.group(2) or me.group(3)
                    tbl = ent_map.get(cls) or ent_map.get(cls.lower())
                    if tbl:
                        break
            lk = f"sql:{tbl}" if tbl else "sql:FOR_UPDATE"
            add(line_no, lk, "db_for_update", line)

    return out


def _extract_spring_path(
    arg: str,
    file_consts: Optional[Dict[str, str]] = None,
    repo_consts: Optional[Dict[str, str]] = None,
) -> str:
    s = arg.strip()
    if not s:
        return ""
    fconsts = file_consts or {}
    rconsts = repo_consts or {}

    def lookup_sym(sym: str) -> Optional[str]:
        sym_s = sym.strip()
        short = sym_s.split(".")[-1]
        for store in (fconsts, rconsts):
            if sym_s in store and not store[sym_s].startswith("__REF__:"):
                return store[sym_s]
            if short in store and not store[short].startswith("__REF__:"):
                return store[short]
        return None

    def resolve_expr(expr: str) -> str:
        e = expr.strip()
        if e.startswith("{") and e.endswith("}"):
            inner_parts = _split_top_level_args(e[1:-1])
            e = inner_parts[0].strip() if inner_parts else ""
        if not e:
            return ""
        pieces: List[str] = []
        for part in re.split(r"\s*\+\s*", e):
            p = part.strip()
            if not p:
                continue
            ml = re.match(r'^"([^"]*)"$', p)
            if ml:
                pieces.append(ml.group(1))
                continue
            if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", p):
                val = lookup_sym(p)
                if val:
                    pieces.append(val)
        return "".join(pieces)

    top_args = _split_top_level_args(s)
    for ta in top_args:
        m = re.match(r"^(?:value|path)\s*=\s*(.+)$", ta.strip(), re.S)
        if m:
            return resolve_expr(m.group(1))
    if top_args:
        first = top_args[0].strip()
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*\s*=", first):
            return resolve_expr(first)
    return ""


def _extract_mq_topic_from_ann(ann_arg: str, file_consts: Dict[str, str], repo_consts: Dict[str, str]) -> str:
    clean = " ".join(ann_arg.split())
    mt = re.search(r'\b(?:topics?|queues)\s*=\s*(\{[^}]+\}|"[^"]+"|[A-Za-z_][A-Za-z0-9_.]*)', clean)
    if mt:
        raw = mt.group(1).strip().strip("{}").strip()
        if raw.startswith('"') and raw.endswith('"'):
            return raw[1:-1][:110]
        short = raw.split(".")[-1]
        val = file_consts.get(raw) or file_consts.get(short) or repo_consts.get(raw) or repo_consts.get(short)
        if val and not val.startswith("__REF__:"):
            return f"{raw}={val}"[:110]
        return raw[:110]
    return clean[:110]


def _compile_fe_api_regex(fe_api_prefixes: Sequence[str]) -> Tuple[Tuple[str, ...], Optional[re.Pattern[str]]]:
    cleaned = [p.strip() for p in fe_api_prefixes if p and p.strip()]
    if not cleaned:
        cleaned = list(DEFAULT_FE_API_PREFIXES)
    # Sort longest first so `/admin-api/` matches before `/api/`
    cleaned = sorted(dict.fromkeys(cleaned), key=len, reverse=True)
    slash_prefixes = [p.rstrip("/") for p in cleaned if p.startswith("/")]
    other_tokens = [p for p in cleaned if not p.startswith("/")]

    alts: List[str] = []
    if slash_prefixes:
        escaped = "|".join(re.escape(p) for p in slash_prefixes)
        alts.append(rf"(?:(?:{escaped})(?:/[a-zA-Z0-9_/\-.{{}}$]+)*)")
    if other_tokens:
        escaped_other = "|".join(re.escape(p) for p in other_tokens)
        alts.append(rf"(?:[^'\"`\s]{{0,40}}(?:{escaped_other})[a-zA-Z0-9_/\-.{{}}$]*)")

    if not alts:
        return tuple(cleaned), None
    pattern = re.compile(r"""['"`](""" + "|".join(alts) + r""")['"`]""")
    return tuple(cleaned), pattern


def _extract_entrypoints_from_file(
    repo: str,
    rel_file: str,
    ext: str,
    lines: List[str],
    file_consts: Optional[Dict[str, str]] = None,
    repo_consts: Optional[Dict[str, str]] = None,
    scan_fe: bool = False,
    fe_prefix_tokens: Sequence[str] = DEFAULT_FE_API_PREFIXES,
    fe_api_regex: Optional[re.Pattern[str]] = None,
    doc_index: Optional[ast_extractor.DocCommentIndex] = None,
) -> List[Tuple[str, str, int, str, str, str, str]]:
    out: List[Tuple[str, str, int, str, str, str, str]] = []
    n_lines = len(lines)
    fconsts = file_consts or {}
    rconsts = repo_consts or {}

    def add_ep(line_no: int, kind: str, name: str, snippet: str) -> None:
        doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
        out.append((repo, rel_file, line_no, kind, name, snippet, doc))

    if ext == ".java":
        full_text = "\n".join(lines)
        is_feign_file = "@FeignClient" in full_text
        class_prefix = ""
        class_seen = False

        def grab_ann_args(start_idx: int, open_paren_col: int, max_lines_ahead: int = 12) -> str:
            line0 = lines[start_idx]
            if ")" in line0[open_paren_col:]:
                return _extract_balanced_parens(line0, open_paren_col, max_chars=480)
            joined = " ".join(
                l.strip() for l in lines[start_idx : min(n_lines, start_idx + max_lines_ahead)]
            )
            pos = joined.find("(", max(0, open_paren_col - (len(line0) - len(line0.lstrip()))))
            if pos < 0:
                pos = joined.find("(")
            return _extract_balanced_parens(joined, pos, max_chars=600) if pos >= 0 else ""

        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "/*")):
                continue
            if not class_seen and re.search(r"\b(?:class|interface|record)\s+[A-Za-z_]", line):
                class_seen = True
                continue
            if "@XxlJob" in line:
                joined = line if ")" in line[line.find("@XxlJob") :] else " ".join(lines[idx : min(n_lines, idx + 4)])
                m = RE_XXL_JOB.search(joined)
                if m:
                    add_ep(line_no, "xxl_job", m.group(1), _clean_snippet(line))
            elif "@Scheduled" in line:
                joined = line if ")" in line[line.find("@Scheduled") :] else " ".join(lines[idx : min(n_lines, idx + 4)])
                m = RE_SCHEDULED.search(joined)
                if m:
                    method_name = "scheduled"
                    for j in range(idx + 1, min(n_lines, idx + 6)):
                        mm = RE_JAVA_METHOD_SIG.search(lines[j])
                        if mm:
                            method_name = mm.group(1)
                            break
                    add_ep(line_no, "scheduled", f"{method_name}({m.group(1).strip()[:60]})", _clean_snippet(line))
            elif "@KafkaListener" in line:
                m = RE_KAFKA_LISTENER.search(line)
                if m:
                    ann_arg = grab_ann_args(idx, m.end() - 1)
                    topic_desc = _extract_mq_topic_from_ann(ann_arg, fconsts, rconsts)
                    if topic_desc:
                        add_ep(line_no, "kafka_listener", topic_desc, _clean_snippet(ann_arg))
            elif "@RocketMQMessageListener" in line:
                m = RE_ROCKETMQ_LISTENER.search(line)
                if m:
                    ann_arg = grab_ann_args(idx, m.end() - 1)
                    topic_desc = _extract_mq_topic_from_ann(ann_arg, fconsts, rconsts)
                    if topic_desc:
                        add_ep(line_no, "rocketmq_listener", topic_desc, _clean_snippet(ann_arg))
            elif "@RabbitListener" in line:
                m = RE_RABBITMQ_LISTENER.search(line)
                if m:
                    ann_arg = grab_ann_args(idx, m.end() - 1)
                    topic_desc = _extract_mq_topic_from_ann(ann_arg, fconsts, rconsts)
                    if topic_desc:
                        add_ep(line_no, "rabbitmq_listener", topic_desc, _clean_snippet(ann_arg))
            elif "Mapping" in line and "@" in line:
                m = RE_SPRING_METHOD_MAP.search(line)
                if m:
                    ann = m.group(1)
                    args = grab_ann_args(idx, m.end() - 1, max_lines_ahead=6)
                    path_part = _extract_spring_path(args, fconsts, rconsts)
                    if not class_seen and ann == "RequestMapping":
                        class_prefix = path_part.rstrip("/")
                    else:
                        verb = ann.replace("Mapping", "").upper()
                        if verb == "REQUEST":
                            verb = "ANY"
                        if class_prefix and path_part:
                            full_path = f"{class_prefix}/{path_part.lstrip('/')}"
                        elif class_prefix:
                            full_path = class_prefix
                        else:
                            full_path = path_part or "/"
                        if not full_path.startswith("/"):
                            full_path = "/" + full_path
                        ep_kind = "feign_client" if is_feign_file else "http_api"
                        add_ep(line_no, ep_kind, f"{verb} {full_path}", _clean_snippet(line))

    elif ext == ".go":
        var_groups: Dict[str, str] = {}
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            if ".Group(" in line:
                mg = RE_GO_GIN_GROUP.search(line)
                if mg:
                    lhs, parent_var, grp_p = mg.group(1), mg.group(2), mg.group(3).rstrip("/")
                    parent_pref = var_groups.get(parent_var, "")
                    full_grp = f"{parent_pref}/{grp_p.lstrip('/')}" if parent_pref else grp_p
                    if not full_grp.startswith("/"):
                        full_grp = "/" + full_grp
                    if lhs:
                        var_groups[lhs] = full_grp.rstrip("/")
            if any(k in line for k in (".GET(", ".POST(", ".PUT(", ".DELETE(", ".PATCH(", ".Any(", ".Handle(", ".Get(", ".Post(", ".Put(", ".Delete(", ".Patch(")):
                mr = RE_GO_GIN_ROUTE.search(line)
                if mr:
                    recv_var, verb, p = mr.group(1), mr.group(2).upper(), mr.group(3)
                    grp_pref = var_groups.get(recv_var, "")
                    full_p = f"{grp_pref}/{p.lstrip('/')}" if (grp_pref and not p.startswith(grp_pref)) else p
                    if not full_p.startswith("/"):
                        full_p = "/" + full_p
                    add_ep(line_no, "go_http", f"{verb} {full_p}", _clean_snippet(line))
            elif "HandleFunc(" in line:
                mh = RE_GO_HTTP_HANDLE.search(line)
                if mh:
                    add_ep(line_no, "go_http", f"ANY {mh.group(1)}", _clean_snippet(line))
            if "Use:" in line and "cobra" in "\n".join(lines[max(0, idx - 3) : idx + 2]):
                mc = RE_GO_COBRA_USE.search(line)
                if mc:
                    add_ep(line_no, "go_cli_cmd", mc.group(1), _clean_snippet(line))
            if ".AddFunc(" in line:
                mcr = RE_GO_CRON.search(line)
                if mcr:
                    add_ep(line_no, "go_cron", f"{mcr.group(1)} -> {mcr.group(2).strip()[:60]}", _clean_snippet(line))
            elif ".Do(" in line and (".Every(" in line or ".Cron(" in line):
                mgc = RE_GO_GOCRON.search(line)
                if mgc:
                    add_ep(line_no, "go_cron", mgc.group(1), _clean_snippet(line))

    elif ext == ".php":
        rel_posix = rel_file.replace("\\", "/")
        is_php_controller = "controller" in rel_posix.lower()
        ctrl = pathlib.Path(rel_file).stem
        m_app_route = RE_PHP_APP_ROUTE_FILE.match(rel_posix)
        php_app_prefix = m_app_route.group(1).strip("/") if m_app_route else ""
        php_brace_depth = 0
        php_group_stack: List[List[Any]] = []
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "#")):
                continue
            if "Route::" in line:
                mg = RE_PHP_ROUTE_GROUP.search(line)
                if mg:
                    php_group_stack.append([php_brace_depth, mg.group(1).strip("/"), False])
                mr = RE_PHP_ROUTE.search(line)
                if mr:
                    raw_route = mr.group(2).strip()
                    clean_route = raw_route.lstrip("/")
                    if php_app_prefix and (
                        clean_route == php_app_prefix or clean_route.startswith(php_app_prefix + "/")
                    ):
                        norm_route = "/" + re.sub(r"/+", "/", clean_route)
                    else:
                        parts = [
                            p for p in (
                                [php_app_prefix]
                                + [g[1] for g in php_group_stack if g[1]]
                                + [clean_route]
                            )
                            if p
                        ]
                        norm_route = "/" + re.sub(r"/+", "/", "/".join(parts)) if parts else "/"
                    add_ep(line_no, "php_route", f"{mr.group(1).upper()} {norm_route}", _clean_snippet(line))
            elif "Action(" in line and "function" in line:
                ma = RE_PHP_ACTION.search(line)
                if ma:
                    add_ep(line_no, "php_action", f"{ctrl}::{ma.group(1)}Action", _clean_snippet(line))
            elif is_php_controller and "public function " in line:
                mc_fn = RE_PHP_CTRL_METHOD.search(line)
                if mc_fn:
                    mname = mc_fn.group(1)
                    if not mname.startswith("__") and not mname.endswith("Action") and mname.lower() not in PHP_CTRL_SKIP_METHODS:
                        add_ep(line_no, "php_controller", f"{ctrl}::{mname}", _clean_snippet(line))
            elif "->setName(" in line:
                mc = RE_PHP_CMD_NAME.search(line)
                if mc:
                    add_ep(line_no, "php_cmd", mc.group(1), _clean_snippet(line))

            if php_group_stack:
                no_q = RE_PHP_QUOTED.sub("", line)
                if "//" in no_q:
                    no_q = no_q.split("//", 1)[0]
                if "#" in no_q:
                    no_q = no_q.split("#", 1)[0]
                php_brace_depth += no_q.count("{") - no_q.count("}")
                for grp_entry in php_group_stack:
                    if php_brace_depth > grp_entry[0]:
                        grp_entry[2] = True
                while php_group_stack and php_group_stack[-1][2] and php_brace_depth <= php_group_stack[-1][0]:
                    php_group_stack.pop()

    elif ext == ".py":
        router_prefixes: Dict[str, str] = {}
        found_py_ep = False
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            mrp = RE_PY_ROUTER_PREFIX.match(line)
            if mrp:
                rvar, rargs = mrp.group(1), mrp.group(2)
                mpref = re.search(r'(?:prefix|url_prefix)\s*=\s*[\'"]([^\'"]+)[\'"]', rargs)
                if mpref:
                    router_prefixes[rvar] = mpref.group(1).rstrip("/")
            if stripped.startswith("@"):
                mh = RE_PY_HTTP_DECORATOR.match(line)
                if mh:
                    rvar, verb_raw, rpath = mh.group(1), mh.group(2).upper(), mh.group(3)
                    if verb_raw in ("ROUTE", "API_ROUTE"):
                        mmeth = re.search(r'methods\s*=\s*\[([^\]]+)\]', line)
                        if mmeth:
                            mverbs = re.findall(r'[\'"]([A-Za-z]+)[\'"]', mmeth.group(1))
                            verb = mverbs[0].upper() if mverbs else "ANY"
                        else:
                            verb = "ANY"
                    else:
                        verb = verb_raw
                    rpref = router_prefixes.get(rvar, "")
                    full_p = f"{rpref}/{rpath.lstrip('/')}" if (rpref and not rpath.startswith(rpref)) else rpath
                    if not full_p.startswith("/"):
                        full_p = "/" + full_p
                    add_ep(line_no, "py_http", f"{verb} {full_p}", _clean_snippet(line))
                    found_py_ep = True
                    continue
                if RE_PY_TASK_DECORATOR.match(line):
                    tname = "py_task"
                    for j in range(idx + 1, min(n_lines, idx + 5)):
                        md = RE_PY_DEF_NAME.match(lines[j])
                        if md:
                            tname = md.group(1)
                            break
                    add_ep(line_no, "py_task", tname, _clean_snippet(line))
                    found_py_ep = True
                    continue

        is_top_level = "/" not in rel_file
        has_main = any('__name__' in l and '__main__' in l for l in lines)
        if (is_top_level or has_main) and not found_py_ep:
            line_no = 1
            snip = rel_file
            for idx, l in enumerate(lines):
                if '__name__' in l and '__main__' in l:
                    line_no = idx + 1
                    snip = _clean_snippet(l)
                    break
            add_ep(line_no, "py_script", rel_file, snip)

    elif ext in FRONTEND_EXTS and scan_fe and fe_api_regex is not None:
        seen_urls: Set[str] = set()
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "/*")):
                continue
            if not any(k in line for k in fe_prefix_tokens):
                continue
            for m in fe_api_regex.finditer(line):
                u = m.group(1).strip()
                u = re.sub(r"\$\{[^}]+\}", "{var}", u)
                if len(u) < 4 or u in seen_urls:
                    continue
                if u.startswith(("@/", "http://", "https://")) or RE_FE_STATIC_ASSET.search(u):
                    continue
                seen_urls.add(u)
                add_ep(line_no, "fe_api_call", u[:120], _clean_snippet(line))

    return out


def _extract_enums_from_file(
    repo: str,
    rel_file: str,
    ext: str,
    lines: List[str],
    doc_index: Optional[ast_extractor.DocCommentIndex] = None,
) -> List[Tuple[str, str, int, str, str, str, str, str]]:
    out: List[Tuple[str, str, int, str, str, str, str, str]] = []

    if ext == ".java":
        if re.search(r"Exception\.java$", rel_file):
            return out
        current_enum = ""
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "*", "/*")):
                continue
            me = RE_JAVA_ENUM_DECL.search(line)
            if me:
                current_enum = me.group(1)
                continue
            if current_enum:
                if stripped.startswith(("private ", "public ", "protected ", "static ")):
                    continue
                m = RE_JAVA_ENUM_ENTRY.match(line)
                if m:
                    sym = m.group(1)
                    code_val = m.group(2).strip('"')
                    doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
                    if not doc and m.group(3):
                        doc = m.group(3).strip()[:180]
                    out.append((repo, rel_file, line_no, current_enum, code_val, sym, _clean_snippet(line), doc))
                    continue
                ms = RE_JAVA_ENUM_SIMPLE.match(line)
                if ms:
                    sym = ms.group(1)
                    doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
                    out.append((repo, rel_file, line_no, current_enum, "", sym, _clean_snippet(line), doc))

    elif ext == ".go":
        fname = pathlib.Path(rel_file).name.lower()
        if not TARGET_ENUM_HINT.search(fname) and not TARGET_ENUM_HINT.search(rel_file):
            return out
        in_const = False
        group = pathlib.Path(rel_file).stem
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if stripped.startswith("const ("):
                in_const = True
                continue
            if in_const and stripped == ")":
                in_const = False
                continue
            if in_const and not stripped.startswith("//"):
                m = RE_GO_CONST_ENTRY.match(line)
                if m:
                    sym, val = m.group(1), m.group(2).strip('"')
                    doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
                    out.append((repo, rel_file, line_no, group, val, sym, _clean_snippet(line), doc))

    elif ext == ".php":
        low_path = rel_file.lower()
        if any(skip in low_path for skip in ("/vendor/", "/sdk/", "/extend/sdk/")):
            return out
        fname = pathlib.Path(rel_file).name
        is_const_loc = bool(re.search(r"(?:Const|Enum)", rel_file, re.IGNORECASE))
        if not (is_const_loc and TARGET_ENUM_HINT.search(fname)):
            return out
        group = pathlib.Path(rel_file).stem
        for idx, line in enumerate(lines):
            line_no = idx + 1
            m = RE_PHP_CONST_ENTRY.match(line)
            if m:
                sym = m.group(1)
                val = m.group(2).strip("'\"").strip()
                if val:
                    doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
                    out.append((repo, rel_file, line_no, group, val, sym, _clean_snippet(line), doc))

    elif ext == ".py":
        current_enum = ""
        enum_indent = -1
        for idx, line in enumerate(lines):
            line_no = idx + 1
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip())
            me = RE_PY_ENUM_DECL.match(line)
            if me:
                current_enum = me.group(1)
                enum_indent = indent
                continue
            if current_enum:
                if indent <= enum_indent:
                    current_enum = ""
                    enum_indent = -1
                    continue
                m = RE_PY_ENUM_ENTRY.match(line)
                if m:
                    sym = m.group(1)
                    val = m.group(2).strip("'\"").strip()
                    doc = doc_index.get_for_line(line_no) if doc_index is not None else ""
                    out.append((repo, rel_file, line_no, current_enum, val, sym, _clean_snippet(line), doc))

    return out


def _normalize_topic_keys(raw_topic: str, yml_props: Dict[str, str]) -> Set[str]:
    keys: Set[str] = set()
    s = raw_topic.strip().strip('"').strip("'").strip()
    if not s:
        return keys
    m_sp = re.match(r"^\$\{([^}:]+)(?::([^}]*))?\}$", s)
    if m_sp:
        prop, default_val = m_sp.group(1).strip(), (m_sp.group(2) or "").strip()
        if prop:
            keys.add(prop.lower())
            if prop in yml_props:
                keys.add(yml_props[prop].lower())
        if default_val:
            keys.add(default_val.lower())
    else:
        if "=" in s:
            lhs, rhs = s.split("=", 1)
            if rhs.strip():
                keys.add(rhs.strip().lower())
            s = lhs.strip()
        if len(s) >= 3 and s.lower() not in ("topic", "destination", "topicname", "true", "false"):
            keys.add(s.lower())
    return keys


def _iter_repo_files(abs_path: str, default_ref: str) -> Iterator[Tuple[str, bytes]]:
    """
    Yield `(rel_posix_path, raw_bytes)` either via disk walk (only when `default_ref == 'working_tree'`)
    or via read-only in-memory `git archive --format=tar <default_ref>`.
    """
    if default_ref == "working_tree":
        root = pathlib.Path(abs_path)
        for dirpath, dirnames, filenames in os.walk(root):
            dp = pathlib.Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames if d not in PRUNE_DIRS and not d.startswith(".")
            )
            for fn in sorted(filenames):
                fp = dp / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                if st.st_size == 0 or st.st_size > MAX_FILE_BYTES:
                    continue
                rel_file = fp.relative_to(root).as_posix()
                try:
                    raw = fp.read_bytes()
                except OSError:
                    continue
                yield rel_file, raw
        return

    proc = subprocess.Popen(
        ["git", "-C", abs_path, "archive", "--format=tar", default_ref],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    err_bytes = b""
    try:
        assert proc.stdout is not None
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                if member.size == 0 or member.size > MAX_FILE_BYTES:
                    continue
                rel_file = re.sub(r"^\./+", "", member.name.replace("\\", "/"))
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                yield rel_file, fobj.read()
    except (tarfile.TarError, OSError) as exc:
        if proc.stderr is not None:
            try:
                err_bytes = proc.stderr.read(2048)
            except OSError:
                err_bytes = b""
        err_msg = err_bytes.decode("utf-8", errors="replace").strip()
        print(
            f"[ProofCore WARN] git archive failed for '{abs_path}' (ref={default_ref}): {exc}"
            + (f" | stderr: {err_msg}" if err_msg else ""),
            file=sys.stderr,
        )
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            if not err_bytes:
                try:
                    err_bytes = proc.stderr.read(2048)
                except OSError:
                    err_bytes = b""
            proc.stderr.close()
        rc = proc.wait()
        if rc != 0 and err_bytes:
            err_msg = err_bytes.decode("utf-8", errors="replace").strip()
            if err_msg:
                print(
                    f"[ProofCore WARN] git archive exited {rc} for '{abs_path}' (ref={default_ref}): {err_msg}",
                    file=sys.stderr,
                )


def scan_single_repo(
    repo_rec: Dict[str, Any],
    scan_opts: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Worker function: extracts deterministic code facts from a repository without modifying disk.
    """
    opts = scan_opts or {}
    core_tables: Set[str] = {t.lower() for t in opts.get("core_tables", [])}
    preserve_schema_prefixes: Tuple[str, ...] = tuple(opts.get("preserve_schema_prefixes", []))
    java_package_prefixes: Tuple[str, ...] = tuple(opts.get("java_package_prefixes", []))
    fe_prefix_tokens, fe_api_regex = _compile_fe_api_regex(opts.get("fe_api_prefixes", DEFAULT_FE_API_PREFIXES))
    parser_engine: str = str(opts.get("parser_engine") or "regex-fallback")

    repo = repo_rec["repo"]
    abs_path = repo_rec["abs_path"]
    default_ref = repo_rec["default_ref"]
    category = repo_rec["category"]

    table_refs: List[Tuple[str, str, int, str, str, str]] = []
    locks: List[Tuple[str, str, int, str, str, str]] = []
    entrypoints: List[Tuple[str, str, int, str, str, str, str]] = []
    deferred_fe_entrypoints: List[Tuple[str, str, int, str, str, str, str]] = []
    enums: List[Tuple[str, str, int, str, str, str, str, str]] = []
    comment_signals: List[Tuple[str, str, int, str, str, str]] = []
    api_exports: List[Tuple[str, str]] = []
    java_imports: List[Tuple[str, str, int]] = []
    sdk_exports: List[Tuple[str, str]] = []
    be_http_calls: List[Tuple[str, str, str, int]] = []
    feign_clients: List[Tuple[str, str, str, int, List[str]]] = []
    service_names: Set[str] = set()
    mq_producers: List[Tuple[str, str, int]] = []
    mq_consumers: List[Tuple[str, str, int]] = []
    yml_props: Dict[str, str] = {}
    scanned_files = 0
    ast_files_parsed = 0
    ext_counts: Dict[str, int] = collections.Counter()

    if repo_rec["status"] != "active" or not abs_path or not default_ref:
        return {
            "repo": repo,
            "scanned_files": 0,
            "ast_files_parsed": 0,
            "detected_lang": repo_rec.get("lang", "other"),
            "detected_category": category,
            "table_refs": table_refs,
            "locks": locks,
            "entrypoints": entrypoints,
            "enums": enums,
            "comment_signals": comment_signals,
            "api_exports": api_exports,
            "java_imports": java_imports,
            "sdk_exports": sdk_exports,
            "be_http_calls": be_http_calls,
            "feign_clients": feign_clients,
            "service_names": [],
            "mq_producers": mq_producers,
            "mq_consumers": mq_consumers,
            "yml_props": yml_props,
        }

    repo_consts: Dict[str, str] = {}
    entity_to_table: Dict[str, str] = {}
    type_to_entity: Dict[str, str] = {}
    ambiguous_entities: Set[str] = set()
    ambiguous_types: Set[str] = set()
    php_fqn_to_table: Dict[str, str] = {}
    lock_candidate_files: List[Tuple[str, str, List[str], Dict[str, str]]] = []
    orm_write_candidate_files: List[Tuple[str, str, str, List[str]]] = []
    deferred_java_ep_files: List[Tuple[str, List[str], Dict[str, str], ast_extractor.DocCommentIndex]] = []
    is_fe_repo = category == "frontend"

    for rel_file, raw in _iter_repo_files(abs_path, default_ref):
        ext = pathlib.Path(rel_file).suffix.lower()

        # Lightweight config scan for service names & MQ topic properties
        if ext in (".yml", ".yaml", ".properties"):
            fname_low = pathlib.Path(rel_file).name.lower()
            if fname_low.startswith(("application", "bootstrap")) and not RE_TEST_PATH.search(rel_file):
                cfg_txt = raw.decode("utf-8", errors="replace")
                for mn in re.finditer(r"(?:spring\.application\.name\s*[:=]\s*|^\s+name:\s*)([a-zA-Z0-9_-]{3,60})", cfg_txt, re.M):
                    if "spring:" in cfg_txt or "spring.application.name" in cfg_txt:
                        nm = mn.group(1).strip()
                        if nm not in ("default", "dev", "prod", "test", "local", "utf-8") and not nm.startswith("$"):
                            service_names.add(nm.lower())
                for mt in re.finditer(r"^\s*([a-zA-Z0-9_.-]*topic[a-zA-Z0-9_.-]*)\s*[:=]\s*['\"]?([a-zA-Z0-9_.-]{3,80})['\"]?", cfg_txt, re.M | re.I):
                    pk, pv = mt.group(1).strip(), mt.group(2).strip()
                    if pv.lower() not in ("true", "false", "null") and not pv.startswith("$"):
                        yml_props[pk] = pv
            continue

        if ext not in SCAN_EXTS:
            continue
        if RE_MINIFIED.search(rel_file) or RE_TEST_PATH.search(rel_file):
            continue
        if is_fe_repo and ext not in FRONTEND_EXTS:
            continue
        if b"\x00" in raw[:2048]:
            continue

        raw_text = raw.decode("utf-8", errors="replace")
        dc = ast_extractor.analyze_source_dual_channel(
            repo, rel_file, ext, raw_text, parser_engine=parser_engine
        )
        text = dc.code_only_text
        lines = dc.code_only_lines
        doc_idx = dc.doc_index
        if dc.engine == "tree-sitter":
            ast_files_parsed += 1
        if dc.comment_signals:
            comment_signals.extend(dc.comment_signals)
        ext_counts[ext] += 1

        if ext in FRONTEND_EXTS:
            if is_fe_repo:
                scanned_files += 1
                entrypoints.extend(
                    _extract_entrypoints_from_file(
                        repo, rel_file, ext, lines,
                        scan_fe=True, fe_prefix_tokens=fe_prefix_tokens, fe_api_regex=fe_api_regex,
                        doc_index=doc_idx,
                    )
                )
            else:
                deferred_fe_entrypoints.extend(
                    _extract_entrypoints_from_file(
                        repo, rel_file, ext, lines,
                        scan_fe=True, fe_prefix_tokens=fe_prefix_tokens, fe_api_regex=fe_api_regex,
                        doc_index=doc_idx,
                    )
                )
            continue

        scanned_files += 1

        # Collect cross-file constant definitions
        if ext in (".java", ".go", ".php", ".py") and re.search(
            r"(?:Const|Constant|CacheKey|RedisKey|redis_key|cache_key|LockKey|lock_key|redis|Api\.java$|settings\.py$|config\.py$)",
            rel_file,
            re.IGNORECASE,
        ):
            fconsts = _collect_file_consts(ext, text)
            repo_consts.update(fconsts)

        # Collect ORM Entity -> table mappings
        if ext in (".java", ".go", ".php", ".py"):
            _collect_orm_mappings_from_file(
                ext, text, lines, entity_to_table, type_to_entity,
                ambiguous_entities, ambiguous_types, php_fqn_to_table,
                preserve_schema_prefixes=preserve_schema_prefixes,
            )
            if (
                (ext == ".java" and any(k in text for k in (".updateById(", ".updateBatchById(", ".save(", ".saveAll(", ".saveAndFlush(", ".saveBatch(", ".saveOrUpdate(", ".insert(", ".insertBatch(", ".deleteById(", ".removeById(", ".remove(", ".update(", "LambdaUpdateWrapper", "UpdateWrapper", "lambdaUpdate(")))
                or (ext == ".go" and any(k in text for k in (".Model(", ".Create(", ".Save(", ".Updates(", ".Update(", ".UpdateColumn", ".Delete(")))
                or (ext == ".php" and any(k in text for k in ("->insert(", "->update(", "->save(", "->delete(", "::create(", "::update(", "::destroy(")))
                or (ext == ".py" and any(k in text for k in (".objects.", ".add(", ".merge(", ".delete(", ".save(", "insert(", "update(", ".query(")))
            ):
                orm_write_candidate_files.append((rel_file, ext, text, lines))

        # Collect Java exports/imports, HTTP calls & MQ producers for call_edges
        if ext == ".java":
            if "@FeignClient" in text:
                m_pkg = re.search(r"^package\s+([\w.]+);", text, re.M)
                m_if = re.search(r"\binterface\s+([A-Za-z_][A-Za-z0-9_]*)", text)
                if m_pkg and m_if:
                    api_exports.append((f"{m_pkg.group(1)}.{m_if.group(1)}", rel_file))
            if ("-sdk" in rel_file.lower() or "/sdk/" in rel_file.lower()) and "package " in text:
                m_pkg = re.search(r"^package\s+([\w.]+);", text, re.M)
                m_cls = re.search(r"\bpublic\s+(?:interface|class)\s+([A-Za-z_][A-Za-z0-9_]*Client)\b", text)
                if m_pkg and m_cls:
                    sdk_exports.append((f"{m_pkg.group(1)}.{m_cls.group(1)}", rel_file))
            # Collect all non-stdlib Java imports so cross-repo API/SDK imports resolve automatically
            for li, ln in enumerate(lines, 1):
                if not ln.lstrip().startswith("import "):
                    continue
                mi = re.match(r"^\s*import\s+(?:static\s+)?([a-zA-Z_][a-zA-Z0-9_.]*)\s*;", ln)
                if not mi:
                    continue
                imp_fqn = mi.group(1)
                if java_package_prefixes and any(imp_fqn.startswith(p) for p in java_package_prefixes):
                    java_imports.append((imp_fqn, rel_file, li))
                elif not imp_fqn.startswith(JAVA_STDLIB_PREFIXES):
                    java_imports.append((imp_fqn, rel_file, li))
            if (
                "@RestController" not in text
                and "@Controller" not in text
                and "@FeignClient" not in text
                and any(
                    k in text
                    for k in (
                        "HttpClient", "HttpRequest", "RestTemplate", "WebClient",
                        "HttpUtil", "OkHttpClient", "CloseableHttpClient", '.resolve("/',
                    )
                )
            ):
                for li, ln in enumerate(lines, 1):
                    ls = ln.strip()
                    if not ls or ls.startswith(("//", "*", "/*", "@")):
                        continue
                    if any(
                        c in ln
                        for c in (
                            ".resolve(", "URI.create", "HttpRequest", "HttpUtil",
                            "restTemplate", "webClient", "OkHttp",
                            "url", "Url", "URL", "PATH", "Path", "ENDPOINT", "endpoint",
                            ".post(", ".get(", ".exchange(",
                        )
                    ):
                        for mp_http in re.finditer(r'"(/[a-zA-Z0-9_/-]{6,80})"', ln):
                            cand = mp_http.group(1)
                            if cand.count("/") >= 2:
                                be_http_calls.append((cand, cand, rel_file, li))
            if any(k in text for k in ("rocketMQTemplate", "kafkaTemplate", "rabbitTemplate", "onsProducer", "mqProducer")):
                for li, ln in enumerate(lines, 1):
                    mv = re.search(r'@Value\s*\(\s*"(\$\{[^}]*topic[^}]*\})"', ln, re.I)
                    if mv:
                        mq_producers.append((mv.group(1), rel_file, li))
                    mp = re.search(
                        r'(?:rocketMQTemplate|kafkaTemplate|rabbitTemplate|onsProducer|mqProducer)\.(?:syncSend|asyncSend|sendOneWay|convertAndSend|sendMessageInTransaction|send)\s*\(\s*(?:"([^"]{3,80})"|([A-Z][A-Za-z0-9_.]*(?:TOPIC|QUEUE)[A-Za-z0-9_]*))',
                        ln,
                    )
                    if mp:
                        mq_producers.append((mp.group(1) or mp.group(2), rel_file, li))

        # Generic Python/Go HTTP client calls & MQ producers/consumers
        if ext == ".py":
            if any(k in text for k in ("requests.", "httpx.", "aiohttp", "urllib")):
                for li, ln in enumerate(lines, 1):
                    if any(c in ln for c in (".get(", ".post(", ".put(", ".delete(", ".patch(", "request(")):
                        for mp_http in re.finditer(r"""['"](/[a-zA-Z0-9_/-]{6,80})['"]""", ln):
                            cand = mp_http.group(1)
                            if cand.count("/") >= 2:
                                be_http_calls.append((cand, cand, rel_file, li))
            if any(k in text for k in ("KafkaProducer", "KafkaConsumer", "basic_publish", "basic_consume", "producer.send")):
                for li, ln in enumerate(lines, 1):
                    mp = re.search(r'(?:producer\.send|basic_publish)\s*\([^)]*?[\'"]([a-zA-Z0-9_.-]{3,80})[\'"]', ln)
                    if mp:
                        mq_producers.append((mp.group(1), rel_file, li))
                    mc = re.search(r'(?:KafkaConsumer|basic_consume)\s*\([^)]*?[\'"]([a-zA-Z0-9_.-]{3,80})[\'"]', ln)
                    if mc:
                        mq_consumers.append((mc.group(1), rel_file, li))

        if ext == ".go":
            if "http.NewRequest" in text or "http.Post" in text or "http.Get" in text:
                for li, ln in enumerate(lines, 1):
                    if any(c in ln for c in ("NewRequest", "http.Post", "http.Get", "url", "URL", "endpoint")):
                        for mp_http in re.finditer(r'"(/[a-zA-Z0-9_/-]{6,80})"', ln):
                            cand = mp_http.group(1)
                            if cand.count("/") >= 2:
                                be_http_calls.append((cand, cand, rel_file, li))

        if ext in BACKEND_SQL_EXTS:
            table_refs.extend(
                _extract_table_refs_from_file(
                    repo, rel_file, ext, lines,
                    core_tables=core_tables,
                    preserve_schema_prefixes=preserve_schema_prefixes,
                )
            )

        # Defer lock extraction until repo_consts & entity_to_table are complete
        if ext in (".java", ".go", ".php", ".py", ".xml", ".sql", ".lua"):
            low_t = text.lower()
            if any(
                kw in low_t
                for kw in (
                    "getlock(", "getfairlock(", "getreadwritelock(", "getspinlock(",
                    "getmultilock(", "setifabsent(", ".setnx(", "setnx(", ".trylock(",
                    "for update", "lockforupdate", "with_for_update", "select_for_update",
                    "distributedlock", "redislock", "redissonlock", "lock4j", "@lock(",
                    "setargs(", "redis.call", "'nx'", '"nx"', "nx=true", ".lock(",
                )
            ):
                fconsts = _collect_file_consts(ext, text)
                lock_candidate_files.append((rel_file, ext, lines, fconsts))

        if ext == ".java" and any(
            k in text for k in ("@FeignClient", "Mapping(", "@KafkaListener", "@RocketMQMessageListener", "@RabbitListener")
        ):
            fconsts_ep = _collect_file_consts(ext, text)
            deferred_java_ep_files.append((rel_file, lines, fconsts_ep, doc_idx))
        else:
            entrypoints.extend(
                _extract_entrypoints_from_file(
                    repo, rel_file, ext, lines,
                    scan_fe=is_fe_repo, fe_prefix_tokens=fe_prefix_tokens, fe_api_regex=fe_api_regex,
                    doc_index=doc_idx,
                )
            )

        if ext in (".java", ".go", ".php", ".py"):
            enums.extend(_extract_enums_from_file(repo, rel_file, ext, lines, doc_index=doc_idx))

    # Auto-detect frontend flat repos that had zero backend source files
    backend_code_count = sum(ext_counts[e] for e in (".java", ".go", ".php", ".py"))
    fe_code_count = sum(ext_counts[e] for e in FRONTEND_EXTS)
    detected_category = category
    if not is_fe_repo and backend_code_count == 0 and fe_code_count > 0:
        detected_category = "frontend"
        scanned_files += fe_code_count
        entrypoints.extend(deferred_fe_entrypoints)

    # Infer dominant language if initial heuristic was "other"
    detected_lang = repo_rec.get("lang", "other")
    if detected_category == "frontend":
        detected_lang = "js/ts"
    elif detected_lang == "other" and ext_counts:
        lang_votes = {
            "java": ext_counts.get(".java", 0),
            "go": ext_counts.get(".go", 0),
            "php": ext_counts.get(".php", 0),
            "python": ext_counts.get(".py", 0),
            "js/ts": fe_code_count,
            "sql": ext_counts.get(".sql", 0),
        }
        top_lang, top_cnt = max(lang_votes.items(), key=lambda kv: kv[1])
        if top_cnt > 0:
            detected_lang = top_lang

    # Pass 2a: Promote verified ORM writes to WRITE_ORM
    for rel_file, ext, text, lines in orm_write_candidate_files:
        table_refs.extend(
            _extract_orm_writes_from_file(
                repo, rel_file, ext, text, lines, entity_to_table, type_to_entity, php_fqn_to_table
            )
        )

    def _resolve_fconsts(fconsts: Dict[str, str]) -> Dict[str, str]:
        resolved: Dict[str, str] = {}
        for k, v in fconsts.items():
            if v.startswith("__REF__:"):
                rest = v[len("__REF__:") :]
                if "|" in rest:
                    sym, suffix = rest.split("|", 1)
                else:
                    sym, suffix = rest, ""
                short = sym.split(".")[-1]
                if sym in repo_consts:
                    resolved[k] = repo_consts[sym] + suffix
                elif short in repo_consts:
                    resolved[k] = repo_consts[short] + suffix
            else:
                resolved[k] = v
        return resolved

    # Pass 2b: Extract locks with full repo_consts & entity_to_table resolution
    for rel_file, ext, lines, fconsts in lock_candidate_files:
        locks.extend(
            _extract_locks_from_file(
                repo, rel_file, ext, lines, _resolve_fconsts(fconsts), repo_consts,
                entity_to_table=entity_to_table,
                preserve_schema_prefixes=preserve_schema_prefixes,
            )
        )

    # Pass 2c: Extract deferred Java entrypoints (Feign / Spring PREFIX / MQ listeners)
    for rel_file, lines, fconsts_ep, doc_idx in deferred_java_ep_files:
        rf = _resolve_fconsts(fconsts_ep)
        eps = _extract_entrypoints_from_file(
            repo, rel_file, ".java", lines, file_consts=rf, repo_consts=repo_consts, doc_index=doc_idx
        )
        entrypoints.extend(eps)
        for ep in eps:
            if ep[3] in ("rocketmq_listener", "kafka_listener", "rabbitmq_listener"):
                mq_consumers.append((ep[4], ep[1], ep[2]))
        full_txt = "\n".join(lines)
        if "@FeignClient" in full_txt:
            for li, ln in enumerate(lines, 1):
                if "@FeignClient" in ln:
                    joined = " ".join(l.strip() for l in lines[li - 1 : min(len(lines), li + 6)])
                    pos = joined.find("(")
                    fc_arg = _extract_balanced_parens(joined, pos, max_chars=400) if pos >= 0 else ""
                    mn = re.search(r'\b(?:name|value)\s*=\s*(?:"([^"]+)"|([A-Za-z_][A-Za-z0-9_.]*))', fc_arg)
                    mu = re.search(r'\burl\s*=\s*"([^"]+)"', fc_arg)
                    fname = ""
                    if mn:
                        if mn.group(1):
                            fname = mn.group(1)
                        elif mn.group(2):
                            sym = mn.group(2)
                            fname = rf.get(sym) or rf.get(sym.split(".")[-1]) or repo_consts.get(sym) or repo_consts.get(sym.split(".")[-1]) or sym
                    furl = mu.group(1) if mu else ""
                    fc_paths = [ep[4].split(" ", 1)[1] for ep in eps if ep[3] == "feign_client" and " " in ep[4]]
                    feign_clients.append((fname, furl, rel_file, li, fc_paths))
                    break

    return {
        "repo": repo,
        "scanned_files": scanned_files,
        "ast_files_parsed": ast_files_parsed,
        "detected_lang": detected_lang,
        "detected_category": detected_category,
        "table_refs": table_refs,
        "locks": locks,
        "entrypoints": entrypoints,
        "enums": enums,
        "comment_signals": comment_signals,
        "api_exports": api_exports,
        "java_imports": java_imports,
        "sdk_exports": sdk_exports,
        "be_http_calls": be_http_calls,
        "feign_clients": feign_clients,
        "service_names": sorted(service_names),
        "mq_producers": mq_producers,
        "mq_consumers": mq_consumers,
        "yml_props": yml_props,
    }


def _norm_http_route(path: str) -> str:
    p = path.split("?", 1)[0].strip()
    if " " in p:
        p = p.split(" ", 1)[1].strip()
    p = re.sub(r"\$\{[^}]+\}|\{[^}]+\}|:[a-zA-Z0-9_]+|<[^>]+>", "{var}", p)
    p = re.sub(r"/+", "/", p).rstrip("/").lower()
    return p


def build_call_edges(
    scan_results: Dict[str, Dict[str, Any]],
    service_repo_map: Optional[Dict[str, str]] = None,
    url_hint_repo_map: Optional[Dict[str, str]] = None,
    fe_api_prefixes: Sequence[str] = DEFAULT_FE_API_PREFIXES,
    frontend_isolation_prefixes: Sequence[str] = (),
) -> List[Tuple[str, str, str, str, str, int]]:
    """
    Build deterministic cross-repo call_edges(caller_repo, target_repo, edge_kind, target_symbol, file_path, line_no):
      1. Java API / SDK import edges (`feign_api_import`, `sdk_client_import`)
      2. @FeignClient service-name, URL hint & HTTP path edges (`feign_http`)
      3. Frontend -> Backend HTTP path edges (`fe_to_be_http`)
      4. MQ producer -> consumer topic edges (`mq_topic`)
      5. Direct backend-to-backend HTTP client calls (`be_http_client`)
    """
    edges: List[Tuple[str, str, str, str, str, int]] = []
    seen: Set[Tuple[str, str, str, str, str]] = set()
    svc_map = service_repo_map or {}
    url_map = url_hint_repo_map or {}
    iso_prefixes = [p for p in frontend_isolation_prefixes if p]

    def add_edge(caller: str, target: str, kind: str, symbol: str, fp: str, ln: int) -> None:
        if not caller or not target or not symbol or caller == target:
            return
        key = (caller, target, kind, symbol, fp)
        if key in seen:
            return
        seen.add(key)
        edges.append((caller, target, kind, symbol[:140], fp, ln))

    api_owner: Dict[str, str] = {}
    sdk_owner: Dict[str, str] = {}
    service_to_repos: Dict[str, Set[str]] = {}
    server_routes: Dict[str, Set[str]] = {}
    mq_consumer_index: Dict[str, List[Tuple[str, str, int]]] = {}

    for svc, rname in svc_map.items():
        if rname in scan_results:
            service_to_repos.setdefault(svc.lower(), set()).add(rname)

    for repo, res in scan_results.items():
        # Map repo short name as implicit service name too (e.g., `order-service`)
        short_repo = repo.split("__")[-1].lower()
        service_to_repos.setdefault(short_repo, set()).add(repo)
        service_to_repos.setdefault(repo.lower(), set()).add(repo)
        for fqn, fp in res.get("api_exports", []):
            if fqn not in api_owner or "-api/" in fp:
                api_owner[fqn] = repo
        for fqn, fp in res.get("sdk_exports", []):
            if fqn not in sdk_owner or "-sdk" in fp.lower():
                sdk_owner[fqn] = repo
        for svc in res.get("service_names", []):
            service_to_repos.setdefault(svc.lower(), set()).add(repo)
        for ep in res.get("entrypoints", []):
            ep_kind, ep_name = ep[3], ep[4]
            if ep_kind in ("http_api", "go_http", "php_route", "py_http"):
                np = _norm_http_route(ep_name)
                if len(np) >= 5 and np.count("/") >= 2:
                    server_routes.setdefault(np, set()).add(repo)
        yprops = res.get("yml_props", {})
        for raw_t, fp, ln in res.get("mq_consumers", []):
            for tk in _normalize_topic_keys(raw_t, yprops):
                mq_consumer_index.setdefault(tk, []).append((repo, fp, ln))

    # 1. Java API & SDK import edges (resolves automatically against discovered exports)
    for caller_repo, res in scan_results.items():
        for fqn, fp, ln in res.get("java_imports", []):
            tgt_api = api_owner.get(fqn)
            if tgt_api and tgt_api != caller_repo:
                add_edge(caller_repo, tgt_api, "feign_api_import", fqn.split(".")[-1], fp, ln)
            tgt_sdk = sdk_owner.get(fqn)
            if tgt_sdk and tgt_sdk != caller_repo:
                add_edge(caller_repo, tgt_sdk, "sdk_client_import", fqn.split(".")[-1], fp, ln)

    # 2. @FeignClient service-name, URL hint & HTTP path edges
    for caller_repo, res in scan_results.items():
        for fname, furl, fp, ln, paths in res.get("feign_clients", []):
            matched_targets: Set[str] = set()
            if fname:
                fn_low = fname.strip().lower()
                for tgt in service_to_repos.get(fn_low, ()):
                    if tgt != caller_repo:
                        matched_targets.add(tgt)
            if not matched_targets and furl:
                url_low = furl.lower()
                for hint, tgt in url_map.items():
                    if hint in url_low and tgt in scan_results and tgt != caller_repo:
                        matched_targets.add(tgt)
            for tgt in sorted(matched_targets):
                sym = paths[0] if paths else (fname or furl)
                add_edge(caller_repo, tgt, "feign_http", sym, fp, ln)
            for p in paths[:15]:
                np = _norm_http_route(p)
                if len(np) >= 5 and np in server_routes:
                    for tgt in sorted(server_routes[np]):
                        if tgt != caller_repo:
                            add_edge(caller_repo, tgt, "feign_http", np, fp, ln)

    # 3. Frontend -> Backend HTTP path edges
    strip_prefixes = list(
        dict.fromkeys(
            [p.rstrip("/").lower() for p in fe_api_prefixes if p.startswith("/") and len(p.rstrip("/")) >= 2]
            + ["/api", "/admin-api", "/app-api", "/v1", "/v2"]
        )
    )
    for caller_repo, res in scan_results.items():
        matched_iso_prefix = next((p for p in iso_prefixes if caller_repo.startswith(p)), None)
        for ep in res.get("entrypoints", []):
            if ep[3] != "fe_api_call":
                continue
            fp, ln, raw_url = ep[1], ep[2], ep[4]
            np = _norm_http_route(raw_url)
            if len(np) < 5:
                continue
            cand_paths = [np]
            for sp in strip_prefixes:
                if np.startswith(sp + "/"):
                    cand_paths.append(np[len(sp) :])
            for cp in cand_paths:
                if cp in server_routes:
                    for tgt in sorted(server_routes[cp]):
                        if tgt == caller_repo:
                            continue
                        if matched_iso_prefix is not None and not tgt.startswith(matched_iso_prefix):
                            continue
                        add_edge(caller_repo, tgt, "fe_to_be_http", cp, fp, ln)
                    break

    # 4. MQ Producer -> Consumer topic edges
    for caller_repo, res in scan_results.items():
        yprops = res.get("yml_props", {})
        for raw_t, fp, ln in res.get("mq_producers", []):
            for tk in _normalize_topic_keys(raw_t, yprops):
                if tk in mq_consumer_index:
                    for tgt_repo, _cfp, _cln in mq_consumer_index[tk]:
                        add_edge(caller_repo, tgt_repo, "mq_topic", tk, fp, ln)

    # 5. Direct backend-to-backend HTTP client calls
    for caller_repo, res in scan_results.items():
        for route_path, disp_sym, fp, ln in res.get("be_http_calls", []):
            np = _norm_http_route(route_path)
            tgts = server_routes.get(np)
            if tgts and len(tgts) == 1:
                tgt = next(iter(tgts))
                if tgt != caller_repo:
                    add_edge(caller_repo, tgt, "be_http_client", disp_sym, fp, ln)

    return edges


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = DELETE;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE TABLE IF NOT EXISTS repos (
            repo TEXT PRIMARY KEY,
            rel_path TEXT,
            category TEXT,
            lang TEXT,
            default_ref TEXT,
            master_sha TEXT,
            default_sha TEXT,
            master_date TEXT,
            workspace_branch TEXT,
            workspace_head TEXT,
            ahead_of_master INTEGER DEFAULT 0,
            behind_master INTEGER DEFAULT 0,
            diverged INTEGER,
            status TEXT,
            scanned_files INTEGER
        );

        CREATE TABLE IF NOT EXISTS table_refs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT,
            file_path TEXT,
            line_no INTEGER,
            table_name TEXT,
            access_mode TEXT,
            snippet TEXT
        );

        CREATE TABLE IF NOT EXISTS locks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT,
            file_path TEXT,
            line_no INTEGER,
            lock_key TEXT,
            lock_protocol TEXT,
            snippet TEXT
        );

        CREATE TABLE IF NOT EXISTS entrypoints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT,
            file_path TEXT,
            line_no INTEGER,
            kind TEXT,
            name TEXT,
            snippet TEXT,
            doc_comment TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS enums_constants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT,
            file_path TEXT,
            line_no INTEGER,
            group_name TEXT,
            code_val TEXT,
            symbol TEXT,
            snippet TEXT,
            doc_comment TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS comment_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT,
            file_path TEXT,
            line_no INTEGER,
            signal_kind TEXT,
            symbol_hint TEXT,
            snippet TEXT
        );

        CREATE TABLE IF NOT EXISTS e1_runtime (
            id TEXT PRIMARY KEY,
            resource_type TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL,
            repo TEXT DEFAULT '',
            cluster TEXT DEFAULT '',
            triggers_json TEXT DEFAULT '[]',
            observed_at TEXT DEFAULT '',
            evidence TEXT DEFAULT '',
            action_hint TEXT DEFAULT '',
            match_aliases_json TEXT DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS call_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            caller_repo TEXT,
            target_repo TEXT,
            edge_kind TEXT,
            target_symbol TEXT,
            file_path TEXT,
            line_no INTEGER
        );

        CREATE TABLE IF NOT EXISTS kb_cards (
            id TEXT PRIMARY KEY,
            layer TEXT,
            kind TEXT,
            path TEXT,
            title TEXT,
            domains_json TEXT,
            triggers_json TEXT,
            tables_json TEXT,
            locks_json TEXT,
            repos_json TEXT,
            keywords_json TEXT,
            evidence TEXT,
            updated TEXT,
            line_count INTEGER,
            body TEXT
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS kb_cards_fts USING fts5(
            card_id UNINDEXED,
            title_tok,
            keywords_tok,
            domains_tok,
            triggers_tok,
            tables_tok,
            locks_tok,
            body_tok,
            tokenize='unicode61'
        );

        CREATE INDEX IF NOT EXISTS idx_table_refs_table ON table_refs(table_name);
        CREATE INDEX IF NOT EXISTS idx_table_refs_repo ON table_refs(repo);
        CREATE INDEX IF NOT EXISTS idx_locks_key ON locks(lock_key);
        CREATE INDEX IF NOT EXISTS idx_locks_repo ON locks(repo);
        CREATE INDEX IF NOT EXISTS idx_entrypoints_kind ON entrypoints(kind);
        CREATE INDEX IF NOT EXISTS idx_entrypoints_repo ON entrypoints(repo);
        CREATE INDEX IF NOT EXISTS idx_entrypoints_name ON entrypoints(name);
        CREATE INDEX IF NOT EXISTS idx_enums_group ON enums_constants(group_name);
        CREATE INDEX IF NOT EXISTS idx_comment_signals_repo ON comment_signals(repo);
        CREATE INDEX IF NOT EXISTS idx_comment_signals_kind ON comment_signals(signal_kind);
        CREATE INDEX IF NOT EXISTS idx_e1_runtime_type ON e1_runtime(resource_type);
        CREATE INDEX IF NOT EXISTS idx_e1_runtime_name ON e1_runtime(name);
        CREATE INDEX IF NOT EXISTS idx_e1_runtime_repo ON e1_runtime(repo);
        CREATE INDEX IF NOT EXISTS idx_e1_runtime_status ON e1_runtime(status);
        CREATE INDEX IF NOT EXISTS idx_call_edges_caller ON call_edges(caller_repo);
        CREATE INDEX IF NOT EXISTS idx_call_edges_target ON call_edges(target_repo);
        CREATE INDEX IF NOT EXISTS idx_call_edges_kind ON call_edges(edge_kind);
        """
    )
    for tbl in ("entrypoints", "enums_constants"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "doc_comment" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN doc_comment TEXT DEFAULT ''")


def discover_kb_markdown_files(
    kb_root: pathlib.Path,
    extra_skip_dirs: Sequence[str] = (),
) -> List[pathlib.Path]:
    files: List[pathlib.Path] = []
    if not kb_root.exists():
        return files
    skip = {"_proofcore", "tools", "engine", ".git", "__pycache__"} | set(extra_skip_dirs)
    for dirpath, dirnames, filenames in os.walk(kb_root):
        dp = pathlib.Path(dirpath)
        rel_parts = dp.relative_to(kb_root).parts if dp != kb_root else ()
        if rel_parts and rel_parts[0] in skip:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in sorted(filenames):
            if fn.lower().endswith(".md"):
                files.append(dp / fn)
    files.sort(key=lambda p: p.as_posix().lower())
    return files


def _as_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def index_kb_cards(
    conn: sqlite3.Connection,
    kb_root: pathlib.Path,
    extra_skip_dirs: Sequence[str] = (),
) -> int:
    conn.execute("DELETE FROM kb_cards")
    conn.execute("DELETE FROM kb_cards_fts")

    md_files = discover_kb_markdown_files(kb_root, extra_skip_dirs=extra_skip_dirs)
    card_rows: List[Tuple[Any, ...]] = []
    fts_rows: List[Tuple[Any, ...]] = []
    seen_ids: Set[str] = set()

    for md_path in md_files:
        rel_path = md_path.relative_to(kb_root).as_posix()
        raw_text = md_path.read_text(encoding="utf-8", errors="replace")
        line_count = len(raw_text.splitlines())
        fm, body, _errs = parse_frontmatter(raw_text)
        fm = fm or {}

        card_id = str(fm.get("id") or md_path.stem).strip()
        if card_id in seen_ids:
            card_id = f"{card_id}__{rel_path}"
        seen_ids.add(card_id)

        layer = str(fm.get("layer") or "").strip()
        kind = str(fm.get("kind") or "").strip()
        title = str(fm.get("title") or md_path.stem).strip()
        domains = _as_list(fm.get("domains"))
        triggers = _as_list(fm.get("triggers"))
        tables = [t.lower() for t in _as_list(fm.get("tables"))]
        locks = _as_list(fm.get("locks"))
        repos = _as_list(fm.get("repos"))
        keywords = _as_list(fm.get("keywords"))
        evidence = str(fm.get("evidence") or "").strip()
        updated = str(fm.get("updated") or "").strip()

        card_rows.append(
            (
                card_id,
                layer,
                kind,
                rel_path,
                title,
                json.dumps(domains, ensure_ascii=False),
                json.dumps(triggers, ensure_ascii=False),
                json.dumps(tables, ensure_ascii=False),
                json.dumps(locks, ensure_ascii=False),
                json.dumps(repos, ensure_ascii=False),
                json.dumps(keywords, ensure_ascii=False),
                evidence,
                updated,
                line_count,
                body,
            )
        )

        fts_rows.append(
            (
                card_id,
                tokenize_for_fts(title),
                tokenize_for_fts(" ".join(keywords)),
                tokenize_for_fts(" ".join(domains)),
                tokenize_for_fts(" ".join(triggers)),
                tokenize_for_fts(" ".join(tables)),
                tokenize_for_fts(" ".join(locks)),
                tokenize_for_fts(body),
            )
        )

    conn.executemany(
        """
        INSERT INTO kb_cards (
            id, layer, kind, path, title,
            domains_json, triggers_json, tables_json, locks_json,
            repos_json, keywords_json, evidence, updated, line_count, body
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        card_rows,
    )
    conn.executemany(
        """
        INSERT INTO kb_cards_fts (
            card_id, title_tok, keywords_tok, domains_tok,
            triggers_tok, tables_tok, locks_tok, body_tok
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        fts_rows,
    )
    return len(card_rows)


def compute_freshness(
    conn: sqlite3.Connection,
    code_root: pathlib.Path,
    kb_root: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    repos_map: Dict[str, Dict[str, Any]] = {}
    for row in conn.execute(
        "SELECT repo, rel_path, default_ref, master_sha, master_date, workspace_branch, diverged, status FROM repos"
    ):
        rinfo = {
            "repo": row[0],
            "rel_path": row[1],
            "default_ref": row[2],
            "master_sha": row[3],
            "master_date": row[4],
            "workspace_branch": row[5],
            "diverged": bool(row[6]),
            "status": row[7],
        }
        # Refresh live default_ref SHA from git when available so `freshness` catches recent `git fetch` updates
        if rinfo["status"] == "active" and rinfo["default_ref"] and rinfo["default_ref"] != "working_tree":
            repo_dir = code_root if rinfo["rel_path"] == "." else (code_root / rinfo["rel_path"])
            if repo_dir.exists():
                rc_live, out_live = run_git(repo_dir, ["rev-parse", rinfo["default_ref"]])
                if rc_live == 0 and out_live:
                    rinfo["master_sha"] = out_live
        repos_map[row[0]] = rinfo

    cards_report: List[Dict[str, Any]] = []
    summary = {
        "cards_checked": 0,
        "pins_fresh": 0,
        "pins_stale": 0,
        "pins_unknown_repo": 0,
        "pins_known_gap": 0,
        "pins_unpinned": 0,
    }

    card_entries: List[Tuple[str, str, str, List[str], str]] = []
    if kb_root is not None and kb_root.exists():
        for md_path in discover_kb_markdown_files(kb_root):
            rel = md_path.relative_to(kb_root).as_posix()
            raw_txt = md_path.read_text(encoding="utf-8", errors="replace")
            fm_raw, _, _ = parse_frontmatter(raw_txt)
            fm = fm_raw or {}
            cid = str(fm.get("id") or md_path.stem)
            title = str(fm.get("title") or md_path.stem)
            raw_repos = fm.get("repos")
            pins_list = raw_repos if isinstance(raw_repos, list) else []
            updated = str(fm.get("updated") or "")
            card_entries.append((cid, rel, title, [str(x) for x in pins_list], updated))
    else:
        for row in conn.execute("SELECT id, path, title, repos_json, updated FROM kb_cards ORDER BY path"):
            card_entries.append((row[0], row[1], row[2], json.loads(row[3] or "[]"), row[4]))

    for card_id, path, title, pins, updated in card_entries:
        summary["cards_checked"] += 1
        pin_results: List[Dict[str, Any]] = []

        for entry in pins:
            if "@" in entry:
                rname, pin_sha = entry.split("@", 1)
                rname, pin_sha = rname.strip(), pin_sha.strip()
            else:
                rname, pin_sha = entry.strip(), ""
            if not rname:
                continue

            info = repos_map.get(rname)
            if info is None:
                summary["pins_unknown_repo"] += 1
                pin_results.append({"repo": rname, "pinned_sha": pin_sha, "status": "unknown_repo"})
                continue

            if info["status"] == "uncloned_known_gap":
                summary["pins_known_gap"] += 1
                pin_results.append({"repo": rname, "pinned_sha": pin_sha, "status": "uncloned_known_gap"})
                continue

            if not pin_sha:
                summary["pins_unpinned"] += 1
                pin_results.append(
                    {
                        "repo": rname,
                        "pinned_sha": "",
                        "master_sha": (info["master_sha"] or "")[:12],
                        "status": "unpinned",
                    }
                )
                continue

            master_sha = info["master_sha"] or ""
            is_wt = info["default_ref"] == "working_tree" or master_sha == "working_tree"
            if is_wt and pin_sha.lower() == "working_tree":
                summary["pins_fresh"] += 1
                pin_results.append(
                    {
                        "repo": rname,
                        "pinned_sha": pin_sha,
                        "master_sha": "working_tree",
                        "status": "fresh",
                        "workspace_diverged": False,
                    }
                )
            elif (not is_wt) and master_sha and master_sha.lower().startswith(pin_sha.lower()):
                summary["pins_fresh"] += 1
                pin_results.append(
                    {
                        "repo": rname,
                        "pinned_sha": pin_sha,
                        "master_sha": master_sha[:12],
                        "status": "fresh",
                        "workspace_diverged": info["diverged"],
                    }
                )
            else:
                summary["pins_stale"] += 1
                commits_behind: Optional[int] = None
                if not is_wt and info["default_ref"]:
                    repo_dir = code_root if info["rel_path"] == "." else (code_root / info["rel_path"])
                    if repo_dir.exists():
                        rc, out = run_git(repo_dir, ["rev-list", "--count", f"{pin_sha}..{info['default_ref']}"])
                        if rc == 0 and out.isdigit():
                            commits_behind = int(out)
                pin_results.append(
                    {
                        "repo": rname,
                        "pinned_sha": pin_sha,
                        "master_sha": master_sha if is_wt else master_sha[:12],
                        "commits_behind": commits_behind,
                        "status": "stale",
                        "workspace_diverged": info["diverged"],
                    }
                )

        card_status = "fresh"
        if any(p["status"] == "unknown_repo" for p in pin_results):
            card_status = "unknown_repo"
        elif any(p["status"] == "stale" for p in pin_results):
            card_status = "stale"
        elif any(p["status"] == "unpinned" for p in pin_results):
            card_status = "unpinned"

        cards_report.append(
            {
                "id": card_id,
                "path": path,
                "title": title,
                "updated": updated,
                "status": card_status,
                "pins": pin_results,
            }
        )

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": summary,
        "cards": cards_report,
    }


def _extra_skip_dirs(kb_root: pathlib.Path, out_dir: pathlib.Path) -> List[str]:
    try:
        rel = out_dir.resolve().relative_to(kb_root.resolve())
        if rel.parts:
            return [rel.parts[0]]
    except ValueError:
        pass
    return []


def index_e1_runtime(
    conn: sqlite3.Connection,
    kb_root: pathlib.Path,
    e1_runtime_file: str = DEFAULT_E1_RUNTIME_FILE,
) -> int:
    """
    Load structured E1 production runtime snapshot (`04-impact/e1-runtime.json` or configured path)
    into SQLite `e1_runtime` table. Returns indexed row count (0 if file absent).
    """
    conn.execute("DELETE FROM e1_runtime")
    e1_path = pathlib.Path(e1_runtime_file)
    if not e1_path.is_absolute():
        e1_path = kb_root / e1_path
    if not e1_path.exists():
        return 0
    raw = json.loads(e1_path.read_text(encoding="utf-8"))
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return 0
    rows: List[Tuple[str, str, str, str, str, str, str, str, str, str, str]] = []
    seen_ids: Set[str] = set()
    for it in items:
        if not isinstance(it, dict):
            continue
        eid = str(it.get("id") or "").strip()
        rtype = str(it.get("resource_type") or "").strip().lower()
        name = str(it.get("name") or "").strip()
        status = str(it.get("status") or "").strip().upper()
        if not eid or not rtype or not name or not status or eid in seen_ids:
            continue
        seen_ids.add(eid)
        repo = str(it.get("repo") or "").strip()
        cluster = str(it.get("cluster") or "").strip()
        triggers = [str(x).strip().upper() for x in _as_list(it.get("triggers")) if str(x).strip()]
        observed_at = str(it.get("observed_at") or raw.get("observed_at") or "").strip()
        evidence = str(it.get("evidence") or "").strip()
        action_hint = str(it.get("action_hint") or "").strip()
        aliases = [str(x).strip() for x in _as_list(it.get("match_aliases")) if str(x).strip()]
        rows.append(
            (
                eid,
                rtype,
                name,
                status,
                repo,
                cluster,
                json.dumps(triggers, ensure_ascii=False),
                observed_at,
                evidence,
                action_hint,
                json.dumps(aliases, ensure_ascii=False),
            )
        )
    if rows:
        conn.executemany(
            """
            INSERT INTO e1_runtime (
                id, resource_type, name, status, repo, cluster,
                triggers_json, observed_at, evidence, action_hint, match_aliases_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def build_all(
    kb_root: Optional[pathlib.Path] = None,
    code_root: Optional[pathlib.Path] = None,
    out_dir: Optional[pathlib.Path] = None,
    config: Optional[KBConfig] = None,
    cards_only: bool = False,
    active_since: Optional[str] = None,
    workers: int = 4,
    scan_working_tree: bool = False,
    quiet: bool = False,
    parser_mode: str = "auto",
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    cfg = config or load_config(kb_root=kb_root, code_root=code_root, out_dir=out_dir)
    eff_kb_root = (kb_root or cfg.kb_root).resolve()
    eff_code_root = (code_root or cfg.code_root).resolve()
    eff_out_dir = (out_dir or cfg.out_dir).resolve()
    eff_active_since = active_since or cfg.active_since or DEFAULT_ACTIVE_SINCE
    skip_dirs = _extra_skip_dirs(eff_kb_root, eff_out_dir)

    eff_out_dir.mkdir(parents=True, exist_ok=True)
    db_path = eff_out_dir / "index.sqlite"
    catalog_path = eff_out_dir / "repo-catalog.json"
    freshness_path = eff_out_dir / "freshness.json"

    if cards_only:
        conn = sqlite3.connect(str(db_path))
        init_schema(conn)
        card_count = index_kb_cards(conn, eff_kb_root, extra_skip_dirs=skip_dirs)
        e1_count = index_e1_runtime(conn, eff_kb_root, cfg.e1_runtime_file)
        now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('cards_indexed_at', ?)", (now_iso,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('kb_cards_count', ?)", (str(card_count),))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('e1_runtime_count', ?)", (str(e1_count),))
        conn.commit()
        freshness = compute_freshness(conn, eff_code_root)
        conn.close()
        freshness_path.write_text(json.dumps(freshness, ensure_ascii=False, indent=2), encoding="utf-8")
        elapsed = round(time.perf_counter() - t0, 2)
        stats = {
            "mode": "cards-only",
            "kb_cards": card_count,
            "e1_runtime": e1_count,
            "freshness_summary": freshness["summary"],
            "elapsed_seconds": elapsed,
            "db_path": str(db_path),
        }
        if not quiet:
            print(
                f"[ProofCore --cards-only] Indexed {card_count} KB cards + {e1_count} E1 items in {elapsed}s -> {db_path}"
            )
        return stats

    # Full build: resolve parser engine once in main process (pre-warms Tree-sitter grammars safely)
    resolved_engine = ast_extractor.resolve_parser_engine(parser_mode)
    if not eff_code_root.exists():
        print(
            f"[ProofCore WARN] code_root does not exist: {eff_code_root} "
            "(update `code_root` in kb.config.json or pass `--code-root <path>`).",
            file=sys.stderr,
        )
    repo_records = discover_repos(
        eff_code_root,
        active_since=eff_active_since,
        uncloned_known_gaps=cfg.uncloned_known_gaps,
        scan_working_tree=scan_working_tree,
        default_branches=cfg.default_branches,
    )
    if eff_code_root.exists() and not any(r["status"] == "active" for r in repo_records) and not scan_working_tree:
        has_subdirs = any(
            c.is_dir() and not c.name.startswith(".") and c.name not in PRUNE_DIRS
            for c in eff_code_root.iterdir()
        )
        if has_subdirs:
            print(
                f"[ProofCore WARN] 0 active git repositories discovered under {eff_code_root}. "
                "If scanning non-git sample/monorepo folders, re-run with `--scan-working-tree`.",
                file=sys.stderr,
            )
    active_recs = [r for r in repo_records if r["status"] == "active"]
    scan_opts = cfg.to_scan_options(scan_working_tree=scan_working_tree, parser_engine=resolved_engine)

    scan_results: Dict[str, Dict[str, Any]] = {}
    max_workers = max(1, min(workers, len(active_recs) or 1))
    if max_workers == 1:
        for rec in active_recs:
            res = scan_single_repo(rec, scan_opts)
            scan_results[res["repo"]] = res
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(scan_single_repo, rec, scan_opts): rec["repo"] for rec in active_recs}
            for fut in concurrent.futures.as_completed(futs):
                res = fut.result()
                scan_results[res["repo"]] = res

    tmp_db = eff_out_dir / "index.sqlite.tmp"
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(str(tmp_db))
    init_schema(conn)

    total_table_refs = 0
    total_locks = 0
    total_entrypoints = 0
    total_enums = 0
    total_comment_signals = 0
    total_files_scanned = 0
    total_ast_files = 0

    catalog_entries: List[Dict[str, Any]] = []
    for rec in repo_records:
        res = scan_results.get(rec["repo"])
        if res:
            rec["scanned_files"] = res["scanned_files"]
            if res.get("detected_lang"):
                rec["lang"] = res["detected_lang"]
            if res.get("detected_category"):
                rec["category"] = res["detected_category"]
            total_files_scanned += res["scanned_files"]
            total_ast_files += int(res.get("ast_files_parsed") or 0)
            if res["table_refs"]:
                conn.executemany(
                    "INSERT INTO table_refs (repo, file_path, line_no, table_name, access_mode, snippet) VALUES (?, ?, ?, ?, ?, ?)",
                    res["table_refs"],
                )
                total_table_refs += len(res["table_refs"])
            if res["locks"]:
                conn.executemany(
                    "INSERT INTO locks (repo, file_path, line_no, lock_key, lock_protocol, snippet) VALUES (?, ?, ?, ?, ?, ?)",
                    res["locks"],
                )
                total_locks += len(res["locks"])
            if res["entrypoints"]:
                conn.executemany(
                    "INSERT INTO entrypoints (repo, file_path, line_no, kind, name, snippet, doc_comment) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    res["entrypoints"],
                )
                total_entrypoints += len(res["entrypoints"])
            if res["enums"]:
                conn.executemany(
                    "INSERT INTO enums_constants (repo, file_path, line_no, group_name, code_val, symbol, snippet, doc_comment) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    res["enums"],
                )
                total_enums += len(res["enums"])
            if res.get("comment_signals"):
                conn.executemany(
                    "INSERT INTO comment_signals (repo, file_path, line_no, signal_kind, symbol_hint, snippet) VALUES (?, ?, ?, ?, ?, ?)",
                    res["comment_signals"],
                )
                total_comment_signals += len(res["comment_signals"])

        conn.execute(
            """
            INSERT INTO repos (
                repo, rel_path, category, lang, default_ref, master_sha, default_sha,
                master_date, workspace_branch, workspace_head, ahead_of_master,
                behind_master, diverged, status, scanned_files
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec["repo"],
                rec["rel_path"],
                rec["category"],
                rec["lang"],
                rec["default_ref"],
                rec["master_sha"],
                rec.get("default_sha", rec["master_sha"]),
                rec["master_date"],
                rec["workspace_branch"],
                rec["workspace_head"],
                rec["ahead_of_master"],
                rec["behind_master"],
                rec["diverged"],
                rec["status"],
                rec["scanned_files"],
            ),
        )
        cat_item = {k: v for k, v in rec.items() if k != "abs_path"}
        cat_item["diverged_from_master"] = bool(rec["diverged"])
        catalog_entries.append(cat_item)

    call_edges = build_call_edges(
        scan_results,
        service_repo_map=cfg.service_repo_map,
        url_hint_repo_map=cfg.url_hint_repo_map,
        fe_api_prefixes=cfg.fe_api_prefixes,
        frontend_isolation_prefixes=cfg.frontend_isolation_prefixes,
    )
    if call_edges:
        conn.executemany(
            "INSERT INTO call_edges (caller_repo, target_repo, edge_kind, target_symbol, file_path, line_no) VALUES (?, ?, ?, ?, ?, ?)",
            call_edges,
        )
    total_call_edges = len(call_edges)

    card_count = index_kb_cards(conn, eff_kb_root, extra_skip_dirs=skip_dirs)
    e1_count = index_e1_runtime(conn, eff_kb_root, cfg.e1_runtime_file)
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta_pairs = [
        ("project_name", cfg.project_name),
        ("built_at", now_iso),
        ("cards_indexed_at", now_iso),
        ("active_since", eff_active_since),
        ("scan_mode", "working_tree" if scan_working_tree else "git_archive"),
        ("parser_engine", resolved_engine),
        ("ast_files_parsed", str(total_ast_files)),
        ("code_root", str(eff_code_root)),
        ("repos_total", str(len(repo_records))),
        ("repos_active", str(len(active_recs))),
        ("repos_dormant", str(sum(1 for r in repo_records if r["status"] == "dormant"))),
        ("repos_uncloned_gap", str(sum(1 for r in repo_records if r["status"] == "uncloned_known_gap"))),
        ("scanned_files", str(total_files_scanned)),
        ("table_refs_count", str(total_table_refs)),
        ("locks_count", str(total_locks)),
        ("entrypoints_count", str(total_entrypoints)),
        ("enums_count", str(total_enums)),
        ("comment_signals_count", str(total_comment_signals)),
        ("e1_runtime_count", str(e1_count)),
        ("call_edges_count", str(total_call_edges)),
        ("kb_cards_count", str(card_count)),
    ]
    conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", meta_pairs)
    conn.commit()
    freshness = compute_freshness(conn, eff_code_root, kb_root=eff_kb_root)
    conn.close()

    os.replace(str(tmp_db), str(db_path))
    for sidecar in ("-wal", "-shm"):
        sc = pathlib.Path(f"{db_path}{sidecar}")
        if sc.exists():
            try:
                sc.unlink()
            except OSError:
                pass

    elapsed = round(time.perf_counter() - t0, 2)
    catalog_doc = {
        "project_name": cfg.project_name,
        "generated_at": now_iso,
        "active_since": eff_active_since,
        "scan_mode": "working_tree" if scan_working_tree else "git_archive",
        "summary": {
            "parser_engine": resolved_engine,
            "ast_files_parsed": total_ast_files,
            "total": len(repo_records),
            "active": len(active_recs),
            "dormant": sum(1 for r in repo_records if r["status"] == "dormant"),
            "empty": sum(1 for r in repo_records if r["status"] == "empty"),
            "uncloned_known_gap": sum(1 for r in repo_records if r["status"] == "uncloned_known_gap"),
            "diverged_from_master": sum(1 for r in repo_records if r["diverged"]),
            "scanned_files": total_files_scanned,
            "table_refs": total_table_refs,
            "locks": total_locks,
            "entrypoints": total_entrypoints,
            "enums_constants": total_enums,
            "comment_signals": total_comment_signals,
            "e1_runtime": e1_count,
            "call_edges": total_call_edges,
            "kb_cards": card_count,
            "elapsed_seconds": elapsed,
        },
        "repos": catalog_entries,
    }
    catalog_path.write_text(json.dumps(catalog_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    freshness_path.write_text(json.dumps(freshness, ensure_ascii=False, indent=2), encoding="utf-8")

    stats = {
        "mode": "full",
        **catalog_doc["summary"],
        "freshness_summary": freshness["summary"],
        "db_path": str(db_path),
        "catalog_path": str(catalog_path),
        "freshness_path": str(freshness_path),
    }
    if not quiet:
        print(
            f"[ProofCore:{resolved_engine}] Built ({cfg.project_name}) in {elapsed}s | repos={stats['total']} "
            f"(active={stats['active']}, dormant={stats['dormant']}, gap={stats['uncloned_known_gap']}, diverged={stats['diverged_from_master']}) | "
            f"files={stats['scanned_files']} (ast={stats['ast_files_parsed']}) | table_refs={stats['table_refs']} | locks={stats['locks']} | "
            f"entrypoints={stats['entrypoints']} | call_edges={stats['call_edges']} | enums={stats['enums_constants']} | "
            f"comment_signals={stats['comment_signals']} | e1_runtime={stats['e1_runtime']} | kb_cards={stats['kb_cards']}"
        )
    return stats


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build deterministic ProofCore SQLite index & KB cards FTS5 index."
    )
    parser.add_argument("--config", type=pathlib.Path, default=None, help="Path to kb.config.json.")
    parser.add_argument("--kb-root", type=pathlib.Path, default=None, help="Path to KB root directory.")
    parser.add_argument("--code-root", type=pathlib.Path, default=None, help="Path to source repositories root.")
    parser.add_argument("--out-dir", type=pathlib.Path, default=None, help="Output directory (defaults to config out_dir or <kb-root>/_proofcore).")
    parser.add_argument("--cards-only", action="store_true", help="Rebuild only kb_cards + e1_runtime + freshness.json.")
    parser.add_argument("--active-since", default=None, help="Commit date threshold YYYY-MM-DD (defaults to config active_since).")
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 4), help="Parallel worker processes.")
    parser.add_argument(
        "--parser",
        choices=["auto", "tree-sitter", "regex"],
        default="auto",
        help="Source parser backend: auto (tree-sitter if installed, else regex), tree-sitter (strict), or regex (zero-dep fallback).",
    )
    parser.add_argument(
        "--scan-working-tree",
        action="store_true",
        help="Allow scanning non-git subdirectories directly from disk (default: strict read-only git archive).",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)

    cfg = load_config(
        config_path=args.config,
        kb_root=args.kb_root,
        code_root=args.code_root,
        out_dir=args.out_dir,
    )
    build_all(
        kb_root=cfg.kb_root,
        code_root=cfg.code_root,
        out_dir=cfg.out_dir,
        config=cfg,
        cards_only=args.cards_only,
        active_since=args.active_since or cfg.active_since,
        workers=args.workers,
        scan_working_tree=args.scan_working_tree,
        quiet=args.quiet,
        parser_mode=args.parser,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        raise SystemExit(0)
