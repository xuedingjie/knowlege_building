"""随机交错账户入账、冻结、扣减、解冻和退款补偿，验证余额约束与金额守恒。"""
from __future__ import annotations

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule


class AccountBalanceStateMachine(RuleBasedStateMachine):
    """用整数分表示金额，每个规则模拟一次完整的原子状态转换。"""

    def __init__(self) -> None:
        super().__init__()
        self.deposited = 0
        self.balance = 0
        self.frozen_amount = 0
        self.deducted = 0
        self.refunds: dict[str, int] = {}

    @property
    def available(self) -> int:
        return self.balance - self.frozen_amount

    @rule(amount=st.integers(min_value=1, max_value=20_000))
    def deposit(self, amount: int) -> None:
        self.deposited += amount
        self.balance += amount

    @rule(amount=st.integers(min_value=1, max_value=10_000))
    def freeze(self, amount: int) -> None:
        if amount <= self.available:
            self.frozen_amount += amount

    @rule(amount=st.integers(min_value=1, max_value=10_000))
    def deduct(self, amount: int) -> None:
        # 扣减用提交时的可用余额判断，余额与扣减累计值一起更新。
        if amount <= self.available:
            self.balance -= amount
            self.deducted += amount

    @rule(amount=st.integers(min_value=1, max_value=10_000))
    def unfreeze(self, amount: int) -> None:
        if amount <= self.frozen_amount:
            self.frozen_amount -= amount

    @rule(
        refund_id=st.sampled_from(["REF-1", "REF-2", "REF-3", "REF-4"]),
        amount=st.integers(min_value=1, max_value=10_000),
    )
    def refund(self, refund_id: str, amount: int) -> None:
        """按流水号补偿已扣金额，重复流水或超额退款保持原状态。"""
        if refund_id in self.refunds or amount > self.deducted - sum(self.refunds.values()):
            return
        self.refunds[refund_id] = amount
        self.balance += amount

    @invariant()
    def amounts_are_non_negative(self) -> None:
        assert self.balance >= 0, f"账户余额为负：{self.balance}"
        assert self.frozen_amount >= 0, f"冻结金额为负：{self.frozen_amount}"
        assert self.available >= 0, f"可用余额为负：{self.available}"

    @invariant()
    def money_is_conserved(self) -> None:
        refunded = sum(self.refunds.values())
        assert 0 <= refunded <= self.deducted
        assert self.balance + self.deducted == self.deposited + refunded


TestAccountBalance = AccountBalanceStateMachine.TestCase
TestAccountBalance.settings = settings(max_examples=120, stateful_step_count=30)


def test_unguarded_stale_deduction_violates_invariant() -> None:
    """两个写入方都看到 800 分可用余额，后提交者跳过守卫时会透支冻结资金。"""
    account = AccountBalanceStateMachine()
    account.deposit(1000)
    account.freeze(200)
    stale_available = account.available
    account.deduct(400)

    assert stale_available >= 500 > account.available
    account.balance -= 500
    account.deducted += 500
    with pytest.raises(AssertionError, match="可用余额为负"):
        account.amounts_are_non_negative()
