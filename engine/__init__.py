"""ProofKB ProofCore engine and progressive knowledge-base CLI."""

from __future__ import annotations

from .config_loader import KBConfig, infer_domains_from_kb, load_config, resolve_valid_domains

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "KBConfig",
    "load_config",
    "infer_domains_from_kb",
    "resolve_valid_domains",
]
