# ProofKB Methodology Handbook

ProofKB is built on four tightly integrated engineering pillars designed specifically for **AI-native engineering teams** maintaining multi-repository, polyglot production systems. Instead of asking humans or LLMs to wade through sprawling wikis or fuzzy vector chunks, ProofKB treats engineering knowledge as **structured, verifiable, commit-anchored evidence**.

---

## Pillar 1: L0–L3 Atomic Topology & Progressive Loading

Large monolithic architecture docs fail both humans and LLMs for the exact same reason: **context rot**. When every domain detail, SQL schema, edge case, and incident note lives inside a 2,000-line wiki page, loading it floods the prompt window and buries the two invariants that actually matter.

ProofKB replaces monolithic wikis with a strict four-layer directed graph of small, atomic Markdown cards:

| Layer | Directory / Files | Role | Loading Rule |
| --- | --- | --- | --- |
| **L0** | `INDEX.md`, `README.md` | Single entry router and evidence policy | Always start here (or via `kb.py prd-check`) |
| **L1** | `01-glossary/`, `02-domains/*.md` | Disambiguation dictionary + 3–8 domain router cards | Load **only** the domains matched by the requirement |
| **L2** | `03-chains/track-*.md`, `04-impact/*.md` | Vertical single-track chains + horizontal cross-cutting blast-radius matrices | Drill down only along matched `TRG-XX` triggers |
| **L3** | `04-impact/e1-runtime-card.md`, `04-impact/landmines/`, `05-playbooks/` | Production E1 liveness triage, verified landmines (`LIVE-BUG` / `LATENT-TRAP`), and review playbooks | Verify before finalizing PRD alignment or technical design |

### Structural Hygiene Gates (`validate --strict-size`)

Every card obeys machine-enforced invariants checked in CI:

1. **Atomic size ceiling**: Every card stays `<= 260` lines (configurable via `max_card_lines`). Oversized docs must be split into domain, chain, or topic cards.
2. **Controlled YAML frontmatter**: Every card carries `id`, `layer`, `kind`, `title`, `domains`, `triggers`, `tables`, `locks`, `repos`, `keywords`, `evidence`, and `updated`.
3. **Domain trigger parity**: Every `02-domains/*.md` card must declare the exact same `TRG-XX` set in its frontmatter and body — preventing silent routing drift.
4. **100% landmine & chain indexing**: Every `LM-*` entry in `04-impact/landmines/*.md` must carry an inline `TRG-XX` tag and be registered in `04-impact/landmines/README.md`; every `03-chains/track-*.md` must be linked from `03-chains/README.md`.
5. **Zero broken links, zero broken anchors, zero orphans**: Every Markdown card must be reachable via relative links starting from `INDEX.md`.
6. **Mandatory `WRONGTYPE` documentation coverage**: Whenever ProofCore detects a cross-language Redis lock protocol clash, `validate` fails unless that lock prefix is explicitly documented in `04-impact/shared-resources-locks.md`.

---

## Pillar 2: `origin/master`-Pure ProofCore Static Fact Graph

Human prose always drifts behind code. ProofKB pairs human-curated atomic cards with **ProofCore**, a deterministic SQLite + FTS5 static fact engine (`engine/build_proofcore.py`).

### Why `git archive` Purity Matters

Developers routinely keep unmerged feature branches, debug prints, or experimental refactors in their local checkouts. A naive filesystem scanner indexes those dirty trees and turns half-baked WIP code into "knowledge."

ProofCore avoids this completely:

- For every discovered Git repository under `code_root`, ProofCore resolves the authoritative default branch (`origin/master`, `origin/main`, or `master`/`main`) and streams files directly into memory using:
  ```bash
  git -C <repo> archive --format=tar <default_ref>
  ```
- It **never** calls `git checkout`, **never** alters working trees, and records workspace divergence (`diverged = true`) separately from the clean baseline.
- For non-git sandboxes or quick demos (such as [AcmeShop](../examples/acmeshop/README.md)), `--scan-working-tree` provides an explicit opt-in fallback.

### The 9 Deterministic Fact Tables

ProofCore parses polyglot codebases (Java, Go, PHP, Python, TypeScript/JavaScript/Vue, XML, SQL, Lua) using Dual-Channel Tree-sitter AST (with an automatic zero-dependency Python stdlib fallback) and populates nine queryable SQLite tables:

1. `repos` — Scanned repositories, active status, commit SHA, date, language, and explicit `uncloned_known_gap` services.
2. `table_refs` — Every SQL and ORM `SELECT` / `INSERT` / `UPDATE` / `DELETE` / entity binding per repo and file/line.
3. `locks` — Distributed lock keys and protocols (`redisson_hash`, `redis_string_setnx`, `redis_lua`, `db_for_update`), powering automatic cross-language **`WRONGTYPE`** detection.
4. `entrypoints` — Spring HTTP controllers, Go Gin/net-http routes, PHP routes/actions, Python CLI scripts, `@XxlJob` / `@Scheduled` / Go cron jobs, MQ listeners, and frontend API calls (with attached `doc_comment`).
5. `enums_constants` — Canonical status/type codes extracted across Java enums, Go `const (...)` blocks, PHP constants, and Python `Enum` definitions (with attached `doc_comment`).
6. `call_edges` — Cross-repo call graph connecting `@FeignClient` imports/routes, frontend-to-backend HTTP paths, MQ producer-to-consumer topics, and internal SDK calls.
7. `comment_signals` — Explicitly non-executable source-comment warnings (`warning_comment`, `commented_guard`, `todo_fixme`) extracted via Channel B without polluting executable fact tables.
8. `e1_runtime` — Structured E1 production runtime snapshot (`RUNNING`/`ACTIVE`/`STOPPED`/`DORMANT`/`RISK_ON`/etc.) loaded from `04-impact/e1-runtime.json` for deterministic `[E1 ...]` badges.
9. `kb_cards` (+ FTS5 index) — Indexed Markdown cards with bilingual (English + CJK bigram) full-text tokenization and commit-SHA pins for `kb.py freshness --strict`.

---

## Pillar 3: `E1 ≠ E2` Runtime Liveness Triage & Log 0-Hit False-Negative Guard

One of the most expensive mistakes in legacy microservices is assuming **source code existence (`E2`) equals live production execution (`E1`)**. Teams routinely waste weeks preserving compatibility with cron jobs or endpoints that were disabled two years ago — or worse, build new features onto dormant handlers that never fire.

### Evidence Hierarchy

- **E1 (Runtime Production Truth)**: Read-only observations of production scheduler status (`RUNNING` vs. `STOPPED`), live feature switches, and verified production traffic — summarized in `04-impact/e1-runtime-card.md`.
- **E2 (Static Source / ProofCore Truth)**: Deterministic facts extracted from `origin/master` code.
- **E3 (Legacy Prose / Verbal Folklore)**: Background context only; never allowed to override E1 or E2.

### The 0-Hit Log False-Negative Guard

When performing strictly read-only production log queries (such as Alibaba Cloud SLS, Datadog, or ELK) to verify whether an endpoint or job is dead, **a single query returning 0 hits does NOT prove the path is dormant**. Before marking any component `[E1 STOPPED]`, operators must verify five false-negative traps:

1. **Time window too narrow**: Monthly billing, end-of-quarter reconciliation, or rare chargeback jobs may not fire within a 24-hour window.
2. **Gateway path rewrite**: The ingress/gateway may strip or rewrite prefixes (e.g., `/api/v1/refund` → `/order/refund`), making naive path searches miss real traffic.
3. **Sampling or log-level filtering**: `INFO` access logs may be sampled or routed to a separate ingress logstore rather than the application error logstore.
4. **Multi-region / multi-cluster logstore partitioning**: Querying only one cluster or logstore misses traffic routed to another deployment group.
5. **Cross-check with scheduler & DB evidence**: Always corroborate log findings against read-only job-scheduler status (e.g., XXL-JOB / Kubernetes CronJob enabled state) and read-only replica write timestamps (`MAX(updated_at)`).

---

## Pillar 4: 4-Track Adversarial Red-Teaming, Blind PRD Replay & Multi-Round Dual-Track Blind Review

A knowledge base that only summarizes happy paths fails when it matters most. ProofKB institutionalizes adversarial verification both **when building the KB** and **when auditing high-risk changes**:

### 1. Four-Track Adversarial Red-Teaming (`02-redteam-hardening.md`)

After bootstrapping initial cards, dispatch four focused read-only audit tracks against `origin/master` + ProofCore:

- **Track A — Colloquial Retrieval Attack**: Attack `kb.py prd-check` and `explore` with 15–20 zero-jargon PM prompts, cross-domain combos, and out-of-scope queries to close alias and ranking misses.
- **Track B — Domain & Chain Gap Sweep**: Compare L1–L3 cards against `origin/master` repos to uncover dropped long-tail lifecycles (partial refunds, reverse cancellations, scheduled scanners, client compatibility, auth/callback traps).
- **Track C — ProofCore Extractor Blind-Spot Audit**: Inspect SQLite `table_refs`, `locks`, `entrypoints`, `call_edges`, and `enums_constants` for false positives or missed ORM writers, lock wrappers, and cross-service routes.
- **Track D — Cross-Domain Graph Audit**: Analyze the `domains × domains` connectivity matrix, `TRG-XX` symmetry, and missing bidirectional bridges between domains, landmines, and playbooks.

Every verified finding is logged as either a **`LIVE-BUG`** (currently triggerable defect in `origin/master`) or a **`LATENT-TRAP`** (safe today only because of an implicit assumption that breaks under future changes), tagged with inline `TRG-XX` codes.

### 2. Blind PRD Replay (`03-prd-blind-replay.md`)

Take 5–10 historical PRDs or real postmortems, feed their requirement summary **blindly** into `kb.py prd-check "<requirement>"`, and score whether ProofKB surfaces:
- Every affected repo and shared table writer;
- Every relevant `WRONGTYPE` lock or concurrency hazard;
- Every real incident root cause or `known_gap`.

Any miss becomes a targeted trigger alias, card refinement, or new `LM-*` entry — turning hindsight into deterministic foresight.

### 3. Multi-Round Isolated Dual-Track Blind Review (`freq × severity >= 5`)

For high-risk KB updates, architecture designs, or production code diffs:

- Run an **isolated, read-only blind reviewer** (fresh context with no authoring bias) alongside the lead reviewer to inspect three dimensions: specification drift, missed concurrency/security/data-consistency defects, and over-engineering/redundant defensive code.
- **Verify every finding at `file:line`**: The lead engineer never blindly forwards reviewer comments; every claimed issue is verified against actual source code and tests first to discard false positives.
- **Deterministic triage threshold (`frequency × severity`)**: Score each verified defect on **Frequency (1–10) × Severity (1–10)**:
  - Score `< 5`: Record as a tracked issue; do **not** churn code or over-engineer for hypothetical edge cases.
  - Score `>= 5`: Mandatory fix before sign-off.
- **Re-review loop after fixes**: Whenever a round fixes one or more `>= 5` defects, launch a **fresh isolated blind review round** focused on regressions and adjacent boundary bugs introduced by the fix — repeating until an isolated round confirms **zero verified `>= 5` defects**.

---

## Putting It Together: The 6-Section Alignment Card

Every `prd-check` investigation converges into a concise **6-Section Alignment Card** before implementation starts:

1. **Business Goal & Affected Domains**
2. **Triggered Rules (`TRG-XX`) & Cross-Repo Blast Radius** (shared tables, locks, call edges)
3. **Applicable Landmines (`LIVE-BUG` / `LATENT-TRAP`)**
4. **E1 Runtime Liveness (`RUNNING` vs. `STOPPED`) & `known_gap` Boundaries**
5. **Open PRD Blind-Spot Questions** (binary decisions for product/business owners)
6. **Mandatory Technical Guards & Minimal Verification Suite**
