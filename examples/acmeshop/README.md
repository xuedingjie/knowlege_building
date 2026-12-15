# AcmeShop Multi-Language Demo

**AcmeShop** is a self-contained, 100% fictional polyglot e-commerce workspace bundled with **ProofKB** so you can test the full workflow in under 60 seconds right after `git clone`.

## What Is Inside

- `sample-repos/` — Three tiny source repositories (Java + Go + Python, no `.git` directories):
  - `acme-order-java`: Spring Boot order refund controller (`POST /order/refund`), Feign client (`@FeignClient(name = "acme-billing-go")` -> `POST /billing/refund`), MyBatis-Plus `@TableName("orders")`, Redisson Hash lock `wallet_balance_lock_`, `@XxlJob("OrderAutoCancelJob")`, and `OrderStatusEnum`.
  - `acme-billing-go`: Gin HTTP handler (`POST /billing/refund`), Go Redis String `SetNX` lock on the **exact same key prefix `wallet_balance_lock_`** (intentional cross-language `WRONGTYPE` clash!), SQL writes to `wallet_account` and `refund_record`, and `RefundPending` / `RefundSuccess` / `RefundFailed` constants.
  - `acme-promo-py`: Python worker writing `user_coupon` and `wallet_account` (making `wallet_account` a **3-language shared writer table**), active job `expire_coupons_job` (`[E1 RUNNING]`), dormant job `legacy_cashback_job` (`[E1 STOPPED]`), and `CouponStatus`.
- `kb/` — Complete valid L0–L3 atomic knowledge base (`kb.config.json`, `INDEX.md`, glossary, 3 domain cards, 2 chain cards, 8 impact cards, 4 landmine entries `LM-COM-01..04`, and 4 playbooks).

## 60-Second Walkthrough

Run these commands from the ProofKB repository root:

```bash
# 1. Build ProofCore SQLite index from sample-repos + kb cards
python engine/build_proofcore.py --config examples/acmeshop/kb/kb.config.json --scan-working-tree

# 2. Screen a realistic PRD requirement for cross-repo blast radius & hidden landmines
python engine/kb.py --config examples/acmeshop/kb/kb.config.json prd-check "用户申请部分退款同时退还优惠券并扣减钱包余额"

# 3. Reverse blast-radius lookup on the 3-language shared table `wallet_account`
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --table wallet_account

# 4. Inspect the cross-language WRONGTYPE lock clash
python engine/kb.py --config examples/acmeshop/kb/kb.config.json impact --lock wallet_balance_lock_

# 5. Run the strict CI quality gate (frontmatter, links, anchors, orphans, line caps, WRONGTYPE doc coverage)
python engine/kb.py --config examples/acmeshop/kb/kb.config.json validate --strict-size
```

## Highlights to Notice in the Output

1. **Cross-Language `WRONGTYPE` Detection**: `impact --lock wallet_balance_lock_` and `prd-check` flag that `acme-order-java` uses `redisson_hash` while `acme-billing-go` uses `redis_string_setnx` on the identical Redis key prefix.
2. **3-Language Shared Table Writers**: `impact --table wallet_account` reveals direct `UPDATE` writers across `acme-order-java`, `acme-billing-go`, and `acme-promo-py`.
3. **Cross-Repo Call Edge**: `acme-order-java` (`BillingFeignClient.java`) -> `acme-billing-go` (`POST /billing/refund`).
4. **E1 vs. E2 Liveness Triage**: `prd-check` distinguishes `[E1 RUNNING]` jobs (`OrderAutoCancelJob`, `expire_coupons_job`) from the dormant `[E1 STOPPED]` job (`legacy_cashback_job`), plus warns about the uncloned production service `risk-gateway-prod`.
