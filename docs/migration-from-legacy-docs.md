# Migrating from Legacy Wikis (Confluence / Notion / Monolithic Markdown)

Most engineering teams already have hundreds of Confluence pages, Notion databases, or sprawling `docs/` folders accumulated over years. **Do not attempt a "big-bang rewrite" or delete legacy docs on day one.** ProofKB is designed for **safe, parallel adoption** followed by an evidence-verified cutover.

---

## Why Big-Bang Migrations Fail

- Copying 300 stale wiki pages into `docs/kb/` merely imports outdated folklore and breaks the `<= 260`-line atomic card discipline.
- Deleting old docs before teams trust the new KB creates resistance and forces engineers back to tribal memory.
- Letting both wikis stay editable forever splits authority and guarantees drift within two weeks.

Instead, follow a **4-Phase Parallel Cutover**.

---

## Phase 1: Scaffold ProofKB Beside Legacy Docs (Day 1)

Keep your existing wiki or legacy Markdown untouched (read-only reference) and initialize ProofKB in a clean, dedicated root such as `docs/kb/`:

```bash
python engine/kb.py init --target ./docs/kb --code-root ./repos --name "MyCompany" --with-skill .
```

Immediately configure `forbidden_link_patterns` in `docs/kb/kb.config.json` to block relative links pointing back into legacy doc folders:

```json
"forbidden_link_patterns": [
  "docs/legacy/",
  "wiki-export/",
  "private/"
]
```

**Why this matters:** `kb.py validate` will reject any new ProofKB card that lazily links to an unverified legacy page instead of distilling verified `E1`/`E2` facts into an atomic card.

---

## Phase 2: Seed from Code First, Mine Legacy Docs Second (Days 2–4)

Invert the usual documentation workflow — **start from `origin/master` code, not from old prose**:

1. Run `python engine/build_proofcore.py --config docs/kb/kb.config.json` to extract exact tables, locks, entrypoints, enums, and cross-repo call edges directly from `origin/master`.
2. Use [`agent-kit/prompts/01-bootstrap-kb.md`](../agent-kit/prompts/01-bootstrap-kb.md) to build your L1 domain cards, L2 single-track chains, and L2 impact matrices from ProofCore + real source files.
3. Only **after** the code-backed skeleton exists, mine your legacy Confluence/Notion/Markdown pages for **three specific things code cannot tell you**:
   - **Business vocabulary & naming traps** → distill into `01-glossary/README.md`.
   - **Historical postmortems & production scars** → verify each one against current `origin/master` first! Keep only confirmed `LIVE-BUG`s and `LATENT-TRAP`s in `04-impact/landmines/`; discard resolved myths.
   - **Uncloned external services or third-party constraints** → register in `04-impact/known-gaps.md` and `uncloned_known_gaps`.
4. Run [`agent-kit/prompts/02-redteam-hardening.md`](../agent-kit/prompts/02-redteam-hardening.md) to uncover hidden bugs the legacy wiki never knew about.

---

## Phase 3: Parallel Validation via Blind PRD Replay (Days 5–7)

Before announcing ProofKB as the team's primary entry point, prove it beats the legacy wiki on real work:

1. Select **5–10 recent PRDs or real production postmortems** from the last 6 months.
2. Run [`agent-kit/prompts/03-prd-blind-replay.md`](../agent-kit/prompts/03-prd-blind-replay.md) — pass each requirement summary into `kb.py --config docs/kb/kb.config.json prd-check "<summary>"` without peeking at the postmortem answer.
3. Compare what `prd-check` caught versus what engineers actually hit during development or production rollout.
4. Close any recall gaps by tuning `triggers.*.aliases`, adding missing `LM-*` landmines, or recording `[E1 RUNNING]` vs. `[E1 STOPPED]` status in `04-impact/e1-runtime-card.md`.
5. Require `validate --strict-size` and `freshness --strict` to pass with **0 errors**.

---

## Phase 4: Clean Cutover & Archival Without Losing History

Once parallel validation demonstrates higher recall and faster onboarding than the old wiki:

1. **Freeze and archive legacy docs (never silently destroy backups)**:
   - For Git-hosted legacy Markdown: move deprecated directories into a clearly labeled read-only archive (e.g., `.backup/legacy-docs-YYYYMMDD/` or an `archive/` branch/folder) and add a one-line redirect banner pointing to `docs/kb/INDEX.md`.
   - For Confluence / Notion: mark old architecture spaces as `[ARCHIVED — Read-Only]` with a link to `docs/kb/INDEX.md`, while keeping non-engineering HR/product folders where they belong.
2. **Make `docs/kb/INDEX.md` the single authoritative entry**:
   - Update your repo `AGENTS.md` / `CLAUDE.md` / onboarding README to route every PRD check, design review, and bug investigation through `kb.py prd-check` and `docs/kb/INDEX.md`.
3. **Establish Dual-Channel Knowledge Sedimentation**:
   - **Channel 1 (Manual / Feature Closeout)**: Whenever a feature, bugfix, or incident changes a state machine, shared table, lock, switch, or client contract, update the corresponding atomic card in the same PR and run:
     ```bash
     python engine/build_proofcore.py --config docs/kb/kb.config.json --cards-only
     python engine/kb.py --config docs/kb/kb.config.json validate --strict-size
     ```
   - **Channel 2 (Scheduled / Merge-to-Master CI)**: Rebuild ProofCore from `origin/master` nightly or on main-branch merge and run `kb.py --config docs/kb/kb.config.json freshness --strict` to alert owners whenever code commits drift ahead of pinned card SHAs.

---

## Cutover Readiness Checklist

- [ ] `kb.config.json` covers all active repos, core shared tables, `service_repo_map`, and `uncloned_known_gaps`.
- [ ] `validate --strict-size` passes with 0 errors and 0 warnings.
- [ ] `freshness --strict` passes with 0 stale or unknown repo pins.
- [ ] Blind replay of >= 5 historical PRDs/postmortems achieves expected blast-radius and landmine recall.
- [ ] E1 runtime card distinguishes `[E1 RUNNING]` vs. `[E1 STOPPED]` jobs for critical domains.
- [ ] Legacy wiki pages are archived read-only (never hard-deleted without backup) and `forbidden_link_patterns` prevents backsliding.
