# Contributing to ProofKB

Thank you for your interest in improving **ProofKB**! ProofKB is designed to remain zero-dependency at runtime (Python 3 standard library + SQLite FTS5), deterministic, read-only toward source repositories, and strictly evidence-backed.

## Development Setup

ProofKB's runtime engine requires **Python 3.10+** with **zero external pip dependencies**. Running the test suite only requires `pytest`:

```bash
python -m pip install pytest
pytest -v tests/
```

Verify the bundled multi-language demo end-to-end:

```bash
python engine/build_proofcore.py --config examples/acmeshop/kb/kb.config.json --scan-working-tree
python engine/kb.py --config examples/acmeshop/kb/kb.config.json prd-check "用户申请部分退款同时退还优惠券并扣减钱包余额"
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --table wallet_account
python engine/kb.py --config examples/acmeshop/kb/kb.config.json validate --strict-size
```

## How to Add a New Language Extractor

ProofCore extracts static engineering facts (table reads/writes, ORM mappings, distributed locks, HTTP/RPC/cron/MQ entrypoints, enums/constants, and cross-repo call edges) via `git archive` streamed in memory (or `--scan-working-tree` for non-git demos).

When adding support for a new language or framework (e.g., Rust, C#/.NET, Ruby, Kotlin, FastAPI, NestJS):

1. **Keep zero runtime dependencies**: Use Python standard library (`re`, `ast`, `json`, `xml.etree.ElementTree`, etc.). Never add third-party parser packages to `engine/`.
2. **Add file extension & language inference**: Register extensions in `SCAN_EXTS` and `infer_lang()` in `engine/build_proofcore.py`.
3. **Implement deterministic extractors**:
   - **Table references**: Extract raw SQL and ORM model-to-table bindings (`SELECT`/`INSERT`/`UPDATE`/`DELETE`, ORM model annotations).
   - **Distributed locks**: Capture lock key expression and lock protocol (`redisson_hash`, `redis_string_setnx`, `redis_lua`, `db_for_update`, etc.) so `WRONGTYPE` clashes are detected automatically.
   - **Entrypoints**: Capture HTTP routes, gRPC/RPC handlers, scheduled jobs, and MQ consumers.
   - **Enums / constants**: Extract status/type code constants used across service boundaries.
   - **Call edges**: Link cross-repo HTTP clients, RPC stubs, and MQ topic producers to target repositories.
4. **Prevent false positives**: Skip test/mock/vendor/minified files and stop-word noise tokens.
5. **Add unit & regression tests**: Add focused tests in `tests/` covering both positive extraction and noisy false-positive rejection.

## Knowledge Card Hygiene Rules

When editing or adding example cards (e.g., `examples/acmeshop/kb/`) or templates (`templates/`):

- **Atomic sizing**: Keep every Markdown card `<= 260` lines (ideally `<= 160` lines) so it passes `validate --strict-size`.
- **Complete YAML frontmatter**: Include all required keys (`id`, `layer`, `kind`, `title`, `domains`, `triggers`, `tables`, `locks`, `repos`, `keywords`, `evidence`, `updated`).
- **Trigger & index parity**:
  - Every `02-domains/*.md` card must have identical `TRG-XX` tags in frontmatter and body.
  - Every `LM-*` landmine entry must include an inline `TRG-XX` tag and be indexed in `04-impact/landmines/README.md`.
  - Every `03-chains/track-*.md` file must be linked in `03-chains/README.md`.
  - Every card must be reachable via relative Markdown links starting from `INDEX.md` (zero orphan cards, zero broken links/anchors).
- **Evidence tagging**: Separate static source code facts (`E2`) from production runtime liveness (`E1`) and never fabricate live traffic or job status from source code alone.

## Zero-Secret & Zero-PII Policy (Mandatory)

Pull requests **MUST NOT** contain:

- Company-proprietary names, internal hostnames, private IP addresses, or internal service/table names from real production systems.
- API keys, tokens, passwords, signing secrets, DSNs, or database connection strings.
- Personally identifiable information (PII) such as phone numbers, emails, ID numbers, or real customer orders/logs.

All examples, tests, and documentation must use clearly fictional entities (such as **AcmeShop**).

## Pull Request Checklist

- [ ] `pytest -v tests/` passes on your machine.
- [ ] `validate --strict-size` passes on `examples/acmeshop/kb/`.
- [ ] No external pip dependencies introduced in `engine/`.
- [ ] No secrets, PII, or proprietary company artifacts anywhere in the diff.
- [ ] Documentation (`README.md`, `README.zh-CN.md`, `docs/*.md`) updated when changing CLI flags or `kb.config.json` schema.
