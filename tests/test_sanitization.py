from __future__ import annotations

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "_proofcore", ".venv", "node_modules"}
TEXT_SUFFIXES = {
    ".py", ".md", ".json", ".yml", ".yaml", ".txt", ".java", ".go", ".php", ".ts", ".js", ".toml", ".xml", ".sql",
}

# Universal open-source hygiene & secret-redaction checks (safe to publish in CI)
HYGIENE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_ipv4", re.compile(r"\b(?:172\.(?:1[6-9]|2\d|3[01])|10\.\d{1,3}|192\.168)\.\d{1,3}\.\d{1,3}\b")),
    ("private_key_header", re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("local_windows_user_path", re.compile(r"[A-Za-z]:\\(?:Users|home)\\", re.IGNORECASE)),
    ("local_unix_user_path", re.compile(r"/(?:Users|home)/[a-zA-Z0-9._-]+/work/", re.IGNORECASE)),
]


def _iter_repo_text_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    self_path = pathlib.Path(__file__).resolve()
    for p in sorted(REPO_ROOT.rglob("*")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if not p.is_file() or p.resolve() == self_path:
            continue
        if p.suffix.lower() in TEXT_SUFFIXES or p.name in ("LICENSE", ".gitignore", "Makefile"):
            files.append(p)
    return files


def test_zero_secrets_ips_or_local_paths() -> None:
    issues: list[str] = []
    files = _iter_repo_text_files()
    assert len(files) >= 50, f"Expected full ProofKB repo tree, found only {len(files)} files"

    for fp in files:
        rel = fp.relative_to(REPO_ROOT).as_posix()
        txt = fp.read_text(encoding="utf-8", errors="replace")
        for label, pat in HYGIENE_PATTERNS:
            for m in pat.finditer(txt):
                line_no = txt.count("\n", 0, m.start()) + 1
                issues.append(f"[{label}] {rel}:{line_no} -> {m.group(0)!r}")

    assert not issues, "Public repository hygiene violation(s):\n" + "\n".join(issues[:30])


def test_no_nested_git_dirs_in_examples_or_templates() -> None:
    nested = [
        p.relative_to(REPO_ROOT).as_posix()
        for sub in ("examples", "templates")
        if (REPO_ROOT / sub).exists()
        for p in (REPO_ROOT / sub).rglob(".git")
    ]
    assert not nested, f"Nested .git directories found: {nested}"
