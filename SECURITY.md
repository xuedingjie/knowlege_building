# Security Policy

## ProofKB's Read-Only Security Posture

ProofKB is engineered for high-trust production codebases and follows a strict **read-only, zero-mutation** architecture:

1. **Zero Workspace Mutation (`git archive` in Memory)**:
   - By default, `engine/build_proofcore.py` reads repository contents strictly via `git -C <repo> archive --format=tar <default_ref>` streamed into memory.
   - ProofKB **never** runs `git checkout`, `git reset`, `git clean`, or `git pull`, and never writes into scanned source repositories.
   - Unmerged local branches and dirty working trees are never mixed into the `origin/master` fact index (unless `--scan-working-tree` is explicitly requested for non-git demo folders).

2. **Strictly Read-Only E1 Production Liveness Triage**:
   - When teams perform optional **E1 runtime verification** (checking whether a cron job, route, or feature switch is `RUNNING` vs `STOPPED`/dormant in production), all queries **must** run against read-only database replicas, read-only log analytics endpoints, or read-only job-scheduler APIs.
   - ProofKB's engine itself never connects to production databases, caches, or message queues; E1 evidence is captured externally via read-only operator/agent workflows and summarized in `04-impact/e1-runtime-card.md`.

3. **Zero Network Calls & Zero External Runtime Dependencies**:
   - The `engine/` package uses only Python 3's standard library (`sqlite3`, `subprocess`, `tarfile`, `re`, `json`, `pathlib`, etc.).
   - No telemetry, no external model API calls, and no remote package fetches occur when running `build_proofcore.py` or `kb.py`.

## Secret & PII Hygiene in Knowledge Cards

Knowledge bases are frequently committed to Git and loaded into AI coding agents. Teams adopting ProofKB **MUST NEVER** commit:

- Credentials, API keys, OAuth tokens, webhook secrets, TLS private keys, or database passwords.
- Production customer PII (names, phone numbers, emails, payment card numbers, government IDs, raw session payloads).
- Unredacted production log dumps or internal infrastructure IP ranges / bastion addresses.

Document **where** a switch or credential is configured (e.g., environment variable name, secret manager key path, config table key) rather than its secret value.

## Reporting a Vulnerability

If you discover a security issue in ProofKB itself — such as command injection in git invocation, path traversal in Markdown link validation or SQLite indexing, or arbitrary file read/write outside the configured KB root:

1. **Do not** open a public GitHub issue with exploit details.
2. Report privately via **GitHub Security Advisories** ("Report a vulnerability" under the repository's **Security** tab), or contact the maintainers through the repository's private security contact.
3. Include:
   - Affected file(s) and line numbers.
   - Minimal reproduction steps or proof-of-concept input.
   - Expected vs. actual security boundary behavior.

Maintainers aim to acknowledge security reports within **72 hours** and publish a fix promptly once verified.
