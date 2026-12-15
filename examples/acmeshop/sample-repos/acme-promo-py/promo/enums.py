"""Canonical coupon status codes persisted in `user_coupon.status`."""

from enum import Enum


class CouponStatus(Enum):
    UNUSED = 1
    LOCKED = 2
    USED = 3
    EXPIRED = 4
