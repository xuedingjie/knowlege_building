[English](README.md) | [简体中文](README.zh-CN.md)

# ProofKB

**Progressive, `origin/master`-pure, evidence-backed knowledge base & blast-radius engine for AI-native engineering teams.**

Zero vector database. Zero always-on server. Zero required `pip` runtime dependencies (pure Python 3 standard library + SQLite FTS5 by default, with optional **Dual-Channel Tree-sitter AST** upgrade and automatic zero-dep regex fallback).

---

## Why Existing Docs & Vector RAG Fail During PRD & Tech Design

When an engineer or AI coding agent reviews a new PRD or writes a technical design across a polyglot microservices codebase, traditional wikis and naive RAG pipelines routinely miss the exact things that cause P0 production incidents: cross-repo writers on a shared table, cross-language Redis lock protocol mismatches (`WRONGTYPE`), dormant crons vs. live crons, and uncloned production services.

| Dimension | Traditional Wiki (Confluence / Notion / Monolithic MD) | Naive Vector RAG | **ProofKB** |
| --- | --- | --- | --- |
| **Source of Truth** | Stale human prose written months ago | Chunked embeddings of stale prose or dirty branches | **`origin/master`-pure `git archive`** streamed in memory + pinned commit SHAs |
| **Cross-Repo Blast Radius** | Relies on tribal memory | Semantic similarity misses exact table writers & RPC edges | **Dual-Channel AST + Deterministic SQLite fact graph** (`table_refs`, `locks`, `entrypoints`, `enums_constants`, `call_edges`, plus non-executable `comment_signals` & preserved `doc_comment`) |
| **Cross-Language Lock Hazards** | Invisible until production outage | Chunks split lock call sites across repos | **Automatic `WRONGTYPE` clash detector** (e.g., Java Redisson Hash vs. Go `SetNX` String) |
| **Live vs. Dead Code (`E1 ≠ E2`)** | Treats every documented job as active | Retrieves dormant code as if it handles live traffic | **Structured SQLite `e1_runtime` table (`04-impact/e1-runtime.json`)** auto-tagging `[E1 RUNNING]` / `[E1 STOPPED]` / `[E1 DORMANT]` / `[E1 RISK_ON]` + `known_gap` registry |
| **AI Context Efficiency** | Dumps thousands of lines, causing context rot | Unpredictable top-k chunk soup | **L0 → L1 → L2 → L3 atomic cards (`<= 260` lines)** routed via deterministic triggers (`TRG-XX`) |
| **Infrastructure Overhead** | SaaS seat cost + manual curation | Vector DB + embedding API + sync daemon | **Single local SQLite file**, pure Python 3 stdlib, CI-verifiable in seconds |

---

## Architecture Overview

```mermaid
flowchart LR
    SRC["Multi-Repo Git Codebase (origin/master)"] -->|"git archive (read-only, in-memory)"| PC["ProofCore SQLite + FTS5"]
    KB_L0["L0: INDEX.md"] --> KB_L1["L1: Glossary & Domain Cards"]
    KB_L1 --> KB_L2["L2: Chains & Impact Matrices"]
    KB_L2 --> KB_L3["L3: Landmines & Playbooks"]
    KB_L0 -.->|"Indexed & Validated"| PC
    E1["E1 Read-Only Runtime Triage (RUNNING vs STOPPED)"] --> TRIAGE["E1 vs E2 Liveness Triage"]
    PC --> TRIAGE
    KB_L3 --> TRIAGE
    TRIAGE -->|"kb.py prd-check / impact / explore"| CARD["6-Section Alignment Card"]
```

---

## 60-Second Quickstart (Try on AcmeShop Demo)

ProofKB ships with **AcmeShop**, a self-contained, 100% fictional Java + Go + Python e-commerce demo (`examples/acmeshop/`) featuring a 3-language shared table (`wallet_account`), an intentional cross-language Redis `WRONGTYPE` lock clash (`wallet_balance_lock_`), a Java-to-Go Feign call edge, live vs. stopped jobs, and an uncloned production fraud gateway (`risk-gateway-prod`).

Clone and run these commands in under 60 seconds (requires **Python 3.10+**; use `python3` on Linux/macOS):

```bash
git clone https://github.com/xuedingjie/knowlege_building.git
cd knowlege_building
python engine/build_proofcore.py --config examples/acmeshop/kb/kb.config.json --scan-working-tree
python engine/kb.py --config examples/acmeshop/kb/kb.config.json prd-check "用户申请部分退款同时退还优惠券并扣减钱包余额"
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --table wallet_account
python engine/kb.py --config examples/acmeshop/kb/kb.config.json validate --strict-size
```

What you will immediately see:
- **`prd-check`** routes the requirement to `TRG-01`..`TRG-03`, surfaces P0 `LIVE-BUG`s (`LM-COM-01` `WRONGTYPE` lock clash, `LM-COM-02` missing refund idempotency key), flags the 3-language `wallet_account` writers + Java→Go `call_edges`, outputs `PRD-01..04` probes & `TD-01..05` must-covers, separates `[E1 RUNNING]` vs. `[E1 STOPPED]` jobs, and warns about `risk-gateway-prod` (`uncloned_known_gap`).
- **`impact --table wallet_account`** lists exact `UPDATE` writers across `acme-order-java`, `acme-billing-go`, and `acme-promo-py`.
- **`validate --strict-size`** runs the full CI hygiene gate (YAML frontmatter, domain trigger parity, 100% landmine indexing, zero broken links/anchors, zero orphans, `<= 260`-line card cap, and `WRONGTYPE` lock documentation coverage).

See [examples/acmeshop/README.md](examples/acmeshop/README.md) for the complete demo walkthrough.

---

## Adopt on Your Own Company Repos in 4 Steps

### Step 1: Scaffold a Fresh KB & Optional Agent Skill

```bash
python engine/kb.py init --target ./docs/kb --code-root ./repos --name "MyCompany" --with-skill .
```

This creates a clean `L0 → L3` skeleton under `./docs/kb/`, a starter `kb.config.json`, and installs the agent skill integration so your AI coding agents automatically consult ProofKB before touching code.

### Step 2: Configure `kb.config.json` & Build ProofCore

Edit `docs/kb/kb.config.json` (domains, core tables, package/API prefixes, service-to-repo map, uncloned known gaps, and `TRG-XX` triggers — see [docs/config-reference.md](docs/config-reference.md)), then scan your repositories strictly from `origin/master`:

```bash
python engine/build_proofcore.py --config docs/kb/kb.config.json
```

> ProofCore reads every Git repo via `git archive --format=tar <default_ref>` streamed into memory. It **never** checks out branches, touches your working tree, or leaks unmerged local edits into the fact index.
>
> **Optional Dual-Channel Tree-sitter AST Upgrade** (`pip install tree-sitter tree-sitter-language-pack`): when installed, `--parser auto` (default) strips commented-out dead SQL/locks/routes cleanly from executable facts while preserving attached `doc_comment` semantics on enums/entrypoints and isolating high-risk comments (`DO NOT ENABLE IN PROD`, commented-out auth checks, real TODOs) in a separate non-executable `comment_signals` table. Without `tree-sitter`, ProofCore transparently falls back to `--parser regex` (pure Python stdlib).

### Step 3: Bootstrap, Red-Team & Replay with Your AI Agent

Use the ready-made agent prompt workflow under `agent-kit/`:

1. [`agent-kit/prompts/01-bootstrap-kb.md`](agent-kit/prompts/01-bootstrap-kb.md) — Populate L1 domain cards, L2 single-track chains, impact matrices, and initial landmines strictly from ProofCore + verified source.
2. [`agent-kit/prompts/02-redteam-hardening.md`](agent-kit/prompts/02-redteam-hardening.md) — Run 4-track adversarial red-teaming (colloquial retrieval attack, domain/chain gap sweep, ProofCore extractor blind-spot audit, cross-domain graph audit) to take recall from ~60% to 95%+ and expose hidden `LIVE-BUG`s and `LATENT-TRAP`s.
3. [`agent-kit/prompts/03-prd-blind-replay.md`](agent-kit/prompts/03-prd-blind-replay.md) — Replay historical PRDs or postmortems blindly against `kb.py prd-check` to verify real recall and close blind spots.

### Step 4: Optional E1 Production Liveness Triage & CI Gate

- Follow [`agent-kit/prompts/04-e1-liveness-and-maintenance.md`](agent-kit/prompts/04-e1-liveness-and-maintenance.md) to annotate `[E1 RUNNING]` vs. `[E1 STOPPED]` jobs/routes using strictly read-only production queries.
- Wire ProofKB into pull-request CI so knowledge never rots:

```bash
# Option A: Full CI gate when source repositories are checked out (validates ProofCore + WRONGTYPE + SHA freshness)
python engine/build_proofcore.py --config docs/kb/kb.config.json
python engine/kb.py --config docs/kb/kb.config.json validate --strict-size
python engine/kb.py --config docs/kb/kb.config.json freshness --strict

# Option B: Fast docs-only PR gate when source repositories are not checked out in CI
python engine/kb.py --config docs/kb/kb.config.json validate --cards-only --strict-size
```

---

## Core CLI Commands

| Command | Purpose |
| --- | --- |
| `engine/build_proofcore.py --config <cfg> [--parser auto\|tree-sitter\|regex]` | Full `origin/master` multi-repo scan (Dual-Channel AST or zero-dep fallback) + KB cards + `e1_runtime` indexing |
| `engine/build_proofcore.py --config <cfg> --cards-only` | Fast local re-index of Markdown cards & `e1-runtime.json` into an existing SQLite DB (< 1s) |
| `engine/kb.py init --target <dir> --code-root <repos>` | Scaffold a new L0–L3 KB and optional AI agent skill |
| `engine/kb.py --config <cfg> prd-check "<requirement>"` | Screen a PRD for triggers, shared writers, `WRONGTYPE` locks, `call_edges`, landmines, E1 status & known gaps |
| `engine/kb.py --config <cfg> explore "<topic>" --depth l1\|l2\|l3\|all` | Progressive search across L0–L3 cards and ProofCore facts |
| `engine/kb.py --config <cfg> impact --table\|--lock\|--enum\|--trigger\|--repo\|--endpoint <target>` | Reverse blast-radius lookup from SQLite fact tables |
| `engine/kb.py --config <cfg> validate --strict-size [--cards-only]` | Strict structural, link, trigger-parity, landmine-index & `WRONGTYPE` doc gate |
| `engine/kb.py --config <cfg> freshness --strict` | Detect stale card pins against live `origin/master` commit SHAs |

---

## Repository Structure

```text
proofkb/
├── engine/                       # Dual-Channel AST (optional Tree-sitter) + zero-dep stdlib & SQLite FTS5 engine
│   ├── ast_extractor.py          # Dual-Channel AST comment masker + DocCommentIndex + comment_signals
│   ├── config_loader.py          # kb.config.json schema loader & zero-config domain inference
│   ├── build_proofcore.py        # Read-only git archive polyglot scanner, E1 & card indexer
│   └── kb.py                     # CLI: init, prd-check, explore, impact, validate, freshness
├── templates/                    # Copy-ready L0-L3 starter templates & kb.config.example.json
├── agent-kit/                    # Universal AI coding agent skill & 4-stage prompt playbooks
│   ├── SKILL.md                  # Agent skill instructions for automatic ProofKB consultation
│   ├── AGENTS.snippet.md         # Drop-in AGENTS.md / CLAUDE.md routing snippet
│   └── prompts/                  # 01-bootstrap, 02-redteam, 03-prd-replay, 04-e1-liveness
├── examples/acmeshop/            # Complete runnable Java + Go + Python demo & valid L0-L3 KB
├── docs/                         # Deep-dive documentation
│   ├── methodology.md            # The 4 engineering pillars behind ProofKB
│   ├── config-reference.md       # Complete kb.config.json reference & polyglot recipes
│   └── migration-from-legacy-docs.md # Migrating from Confluence/Notion/legacy wikis
├── tests/                        # Unit and end-to-end pytest suite
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

---

## Documentation

- [Methodology Handbook](docs/methodology.md) — L0–L3 atomic topology, `origin/master` ProofCore graph, `E1 ≠ E2` liveness triage, and adversarial red-teaming.
- [Configuration Reference (`kb.config.json`)](docs/config-reference.md) — Every field, default, discovery order, and Java/Go/PHP/Python/TS customization patterns.
- [Migrating from Legacy Docs](docs/migration-from-legacy-docs.md) — How to adopt ProofKB alongside Confluence/Notion/legacy Markdown without disrupting delivery.
- [AI Agent Skill (`agent-kit/SKILL.md`)](agent-kit/SKILL.md) — Plug ProofKB directly into your AI coding assistant workflow.
- [AcmeShop Demo Guide](examples/acmeshop/README.md) — Walk through the bundled polyglot example.
- [Security Policy](SECURITY.md) · [Contributing Guide](CONTRIBUTING.md) · [MIT License](LICENSE)
