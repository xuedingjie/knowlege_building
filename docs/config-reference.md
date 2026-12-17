# `kb.config.json` Configuration Reference

ProofKB works out of the box with zero configuration for minimal setups, and scales to large polyglot organizations through a single declarative `kb.config.json` file loaded by `engine/config_loader.py`.

---

## Discovery Precedence & CLI Overrides

When running `engine/build_proofcore.py` or `engine/kb.py`, ProofKB locates configuration in this strict order:

1. **Explicit `--config <path>`**: Raises `FileNotFoundError` if the specified file does not exist.
2. **Implicit `<kb_root>/kb.config.json`**: Checked automatically when `--kb-root` is provided, otherwise checks `./kb.config.json` in the current working directory, then `<repo_root>/kb.config.json`.
3. **Built-in generic defaults**: Used if no config file is found.

Explicit CLI flags (`--kb-root`, `--code-root`, `--out-dir`) always override their corresponding JSON fields.

### Path Resolution Rules

- `kb_root` and `code_root` are resolved relative to the **directory containing `kb.config.json`** (unless given as absolute paths).
- `out_dir` is resolved relative to the **resolved `kb_root`** (unless given as an absolute path).

---

## Full Schema Reference

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `project_name` | `string` | `"MyProject"` | Human-readable project or organization name shown in CLI reports. |
| `kb_root` | `string` | `"."` | Path to the Markdown knowledge base root containing `INDEX.md`. |
| `code_root` | `string` | `"../repos"` | Root directory containing one or more source repositories to scan. |
| `out_dir` | `string` | `"_proofcore"` | Output directory (inside `kb_root`) where `index.sqlite` and JSON summaries are written. |
| `active_since` | `string` (`YYYY-MM-DD`) | `"2024-01-01"` | Cutoff date for marking Git repos as `active` vs. `dormant` based on default branch commit date. |
| `default_branches` | `string[]` | `["master", "main"]` | Ordered fallback default branch names checked after `refs/remotes/origin/HEAD`. Add e.g. `"develop"` for git-flow repos so ProofCore never falls back to an unmerged feature branch. |
| `max_card_lines` | `integer` (`>= 50`) | `260` | Maximum allowed lines per Markdown card enforced by `validate --strict-size`. |
| `domains` | `string[]` | `[]` (auto-inferred) | Controlled vocabulary of valid domain slugs. When empty, auto-inferred from `02-domains/*.md` filenames, their YAML `domains`, and `triggers.*.domains`. |
| `core_tables` | `string[]` | `[]` | Lowercase core database table names prioritized in table-reference normalization and impact ranking. |
| `preserve_schema_prefixes` | `string[]` | `[]` | Lowercase DB schema prefixes preserved verbatim (e.g. `["analytics", "billing_v2"]`) instead of stripping `schema.table` to `table`. |
| `java_package_prefixes` | `string[]` | `[]` | Internal Java package roots (e.g. `["com.acmeshop", "org.acme"]`) used to recognize internal Feign API / SDK imports for `call_edges`. |
| `fe_api_prefixes` | `string[]` | `["/api/", "/admin-api/", "/app-api/", "/v1/", "/v2/"]` | URL prefixes scanned in `.js/.ts/.jsx/.tsx/.vue` frontend repos to build `fe_to_be_http` call edges. |
| `service_repo_map` | `Record<string, string>` | `{}` | Maps lowercase RPC/Feign service names (from `@FeignClient(name = "...")`) to scanned repository names. |
| `url_hint_repo_map` | `Record<string, string>` | `{}` | Maps lowercase URL substring hints (from `@FeignClient(url = "...")` or HTTP clients) to scanned repository names. |
| `frontend_isolation_prefixes` | `string[]` | `[]` | Repo-name prefixes (e.g. `["cloud__"]`) enforcing that frontends with a prefix only link `fe_to_be_http` edges to backends sharing that prefix, eliminating cross-stack route false positives. |
| `uncloned_known_gaps` | `UnclonedGap[]` | `[]` | Explicit registry of live production services not cloned into `code_root` (inserted into `repos` with `status = "uncloned_known_gap"`). |
| `forbidden_link_patterns` | `string[]` | `["private/", "docs/private/"]` | Substring patterns forbidden in relative Markdown links during `validate` (prevents leaking links to legacy or private folders). |
| `require_nonempty_tables` | `string[]` | `["repos"]` | ProofCore SQLite tables asserted non-empty during `validate`. Set to the applicable tables (out of the 9 fact tables) in mature repos for strict scanner regression protection. |
| `triggers` | `Record<string, TriggerSpec>` | `{}` | Controlled trigger catalog (`TRG-01`..`TRG-NN`) driving `prd-check`, `explore`, and `validate` domain trigger parity. |
| `capability_known_gaps` | `CapabilityGap[]` | `[]` | Explicit capability boundaries or uncloned-service alerts surfaced automatically during `prd-check`. |
| `e1_runtime_file` | `string` | `"04-impact/e1-runtime.json"` | Optional structured E1 production runtime snapshot JSON (relative to `kb_root`) indexed into SQLite `e1_runtime` table and validated for schema, content parity, and zero secrets/private IPs. |

---

## Nested Object Schemas

### `uncloned_known_gaps[]`

```json
{
  "repo": "risk-gateway-prod",
  "rel_path": "uncloned/risk-gateway-prod",
  "category": "backend",
  "lang": "java",
  "note": "External fraud gateway running in production; source not cloned in workspace."
}
```

- `repo` *(required)*: Service identifier shown in `repos` and `prd-check`.
- `rel_path` *(optional, default `uncloned/<repo>`)*: Virtual relative path.
- `category` *(optional, default `"backend"`)*: `"backend"`, `"frontend"`, `"fullstack"`, or `"infra"`.
- `lang` *(optional, default `"other"`)*: Primary language label.
- `note` *(optional)*: Short explanation of why it is uncloned and what to check before modifying adjacent paths.

### `triggers.<TRG-ID>`

```json
"TRG-02": {
  "title": "Wallet Balance Concurrent Writes & Distributed Lock Protocol",
  "domains": ["payments-wallet", "orders", "promotions"],
  "tables": ["wallet_account", "refund_record"],
  "locks": ["wallet_balance_lock_"],
  "entry_hints": ["OrderRefundService", "ProcessRefund", "rollback_coupon_on_refund"],
  "aliases": [
    "wallet", "wallet_account", "wallet_balance_lock_", "WRONGTYPE",
    "Redisson", "SetNX", "钱包", "钱包余额", "分布式锁"
  ]
}
```

- Keys are automatically uppercased (`TRG-01`, `TRG-02`, ...).
- `aliases` supports plain bilingual phrases, exact ASCII identifiers (matched with identifier boundaries so `"order"` does not falsely match `"order_bill"`), and targeted regex patterns containing `(`, `?`, or `{` (e.g., `"refund(?!_log)"`).

### `capability_known_gaps[]`

```json
{
  "id": "external-fraud-gateway",
  "title": "Production Fraud Gateway (risk-gateway-prod — uncloned_known_gap)",
  "detail": "Refund requests pass through external service risk-gateway-prod before crediting wallets; source is not cloned locally.",
  "tables": ["orders", "refund_record"],
  "entry_hints": ["risk-gateway-prod", "OrderRefundController"],
  "triggers": ["TRG-01", "TRG-04"],
  "aliases": ["fraud", "risk-gateway-prod", "风控", "反欺诈"],
  "match_on_triggers": true
}
```

- When `match_on_triggers` is `true`, the gap alert surfaces whenever **any** trigger in `triggers` fires during `prd-check` — even if none of the explicit `aliases` appear verbatim in the user's query.

---

## Polyglot Customization Recipes

### 1. Java + Go + Python Microservices (e.g., AcmeShop)

```json
{
  "project_name": "AcmeShop",
  "kb_root": ".",
  "code_root": "../sample-repos",
  "java_package_prefixes": ["com.acmeshop"],
  "service_repo_map": {
    "acme-billing-go": "acme-billing-go",
    "acme-inventory-java": "acme-inventory-java"
  },
  "core_tables": ["orders", "wallet_account", "refund_record", "user_coupon"],
  "require_nonempty_tables": [
    "repos", "table_refs", "locks", "entrypoints", "enums_constants", "call_edges", "kb_cards"
  ]
}
```

### 2. Legacy PHP Monolith + New Java/Go Services + TypeScript Frontends

When migrating from a legacy PHP monolith to a new cloud-native Java/Go stack with separate admin portals:

```json
{
  "project_name": "RetailPlatform",
  "kb_root": ".",
  "code_root": "../../code_repository",
  "active_since": "2025-01-01",
  "preserve_schema_prefixes": ["ledger_shard", "open_api"],
  "java_package_prefixes": ["com.retail.platform", "com.retail.cloud"],
  "fe_api_prefixes": ["/api/", "/admin-api/", "/merchant-api/", "/order/", "/billing/"],
  "service_repo_map": {
    "php-core-api": "backend__php__core-monolith",
    "order-service": "cloud__java__order-service",
    "billing-go": "backend__go__billing-api"
  },
  "url_hint_repo_map": {
    "legacy-php.internal": "backend__php__core-monolith",
    "billing-api.internal": "backend__go__billing-api"
  },
  "frontend_isolation_prefixes": ["cloud__"],
  "forbidden_link_patterns": [
    "legacy-wiki/",
    "docs/archive/",
    "private/"
  ]
}
```

Why `frontend_isolation_prefixes: ["cloud__"]` helps here: if both your legacy stack and new `cloud__` stack expose generic routes like `/system/config` or `/user/profile`, isolating `cloud__` frontends prevents `cloud__web-admin` from creating noisy false call edges into `backend__php__core-monolith`.

### 3. Minimal Zero-Config Starter

For a small single-language repo or quick evaluation, you can omit `kb.config.json` entirely and pass `--kb-root` and `--code-root`:

```bash
python engine/build_proofcore.py --kb-root ./docs/kb --code-root ./repos
python engine/kb.py --kb-root ./docs/kb validate --strict-size
```

ProofKB automatically infers `domains` from `./docs/kb/02-domains/*.md` and applies sensible built-in defaults.
