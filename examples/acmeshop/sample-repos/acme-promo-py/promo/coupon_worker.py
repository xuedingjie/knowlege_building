"""Promotion coupon rollback and scheduled lifecycle workers for AcmeShop."""

from __future__ import annotations

from promo.enums import CouponStatus


def rollback_coupon_on_refund(conn, coupon_id: int, user_id: str, cashback_cents: int) -> None:
    """Restore coupon state and reverse promotional wallet cashback during partial refund.

    Known hazard (LM-COM-03): mutates `wallet_account` directly without acquiring
    `wallet_balance_lock_<user_id>`, forming a 3rd-language writer alongside Java and Go.
    """
    cur = conn.cursor()
    cur.execute(
        "UPDATE user_coupon SET status = %s WHERE id = %s",
        (CouponStatus.UNUSED.value, coupon_id),
    )
    if cashback_cents > 0:
        cur.execute(
            "UPDATE wallet_account SET balance = balance - %s WHERE user_id = %s",
            (cashback_cents, user_id),
        )
    conn.commit()


def expire_coupons_job(conn) -> int:
    """Active nightly scheduler ([E1 RUNNING]) marking overdue unused coupons as EXPIRED."""
    cur = conn.cursor()
    cur.execute(
        "UPDATE user_coupon SET status = %s WHERE status = %s AND expire_at < NOW()",
        (CouponStatus.EXPIRED.value, CouponStatus.UNUSED.value),
    )
    conn.commit()
    return cur.rowcount


def legacy_cashback_job(conn, user_id: str, bonus_cents: int) -> int:
    """Dormant legacy batch job ([E1 STOPPED] in production scheduler since 2025-10).

    Still exists in source code (`E2` present), demonstrating why E1 production liveness
    triage is mandatory before treating every repository cron as live traffic.
    """
    cur = conn.cursor()
    cur.execute(
        "UPDATE wallet_account SET balance = balance + %s WHERE user_id = %s",
        (bonus_cents, user_id),
    )
    conn.commit()
    return cur.rowcount


if __name__ == "__main__":
    print("AcmeShop promo coupon worker CLI: invoke expire_coupons_job or rollback_coupon_on_refund.")
