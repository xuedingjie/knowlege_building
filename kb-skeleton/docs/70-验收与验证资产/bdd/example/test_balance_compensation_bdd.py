"""用内存账户执行冻结、扣减、解冻和退款补偿的业务场景，金额单位为分。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

scenarios(str(Path(__file__).with_name("balance_compensation.feature")))


@dataclass
class BalanceLedger:
    """记录单个账户的余额与冻结额，并按退款流水号去重。"""

    balance: int
    frozen_amount: int = 0
    net_deducted: int = 0
    refunded_ids: set[str] = field(default_factory=set)

    @property
    def available(self) -> int:
        return self.balance - self.frozen_amount

    def freeze(self, amount: int) -> None:
        if not 0 < amount <= self.available:
            raise ValueError("可用余额不足")
        self.frozen_amount += amount

    def deduct(self, amount: int) -> None:
        if not 0 < amount <= self.available:
            raise ValueError("可用余额不足")
        self.balance -= amount
        self.net_deducted += amount

    def unfreeze(self, amount: int) -> None:
        if not 0 < amount <= self.frozen_amount:
            raise ValueError("冻结金额不足")
        self.frozen_amount -= amount

    def refund(self, refund_id: str, amount: int) -> None:
        """将已扣金额退回余额，重复流水直接返回，金额超限时保留原状态。"""
        if refund_id in self.refunded_ids:
            return
        if not 0 < amount <= self.net_deducted:
            raise ValueError("退款金额超过待补偿扣减额")
        self.balance += amount
        self.net_deducted -= amount
        self.refunded_ids.add(refund_id)


@given(parsers.parse("账户余额为 {balance:d} 分"), target_fixture="ledger")
def open_account(balance: int) -> BalanceLedger:
    return BalanceLedger(balance)


@when(parsers.parse("冻结 {amount:d} 分"))
def freeze_balance(ledger: BalanceLedger, amount: int) -> None:
    ledger.freeze(amount)


@when(parsers.parse("扣减 {amount:d} 分"))
def deduct_balance(ledger: BalanceLedger, amount: int) -> None:
    ledger.deduct(amount)


@when(parsers.parse("解冻 {amount:d} 分"))
def unfreeze_balance(ledger: BalanceLedger, amount: int) -> None:
    ledger.unfreeze(amount)


@when(parsers.parse('收到退款补偿 "{refund_id}" 金额 {amount:d} 分'))
def refund_balance(ledger: BalanceLedger, refund_id: str, amount: int) -> None:
    ledger.refund(refund_id, amount)


@when(parsers.parse("尝试扣减 {amount:d} 分"), target_fixture="rejection")
def attempt_deduction(ledger: BalanceLedger, amount: int) -> str:
    with pytest.raises(ValueError) as exc:
        ledger.deduct(amount)
    return str(exc.value)


@when(parsers.parse("尝试解冻 {amount:d} 分"), target_fixture="rejection")
def attempt_unfreeze(ledger: BalanceLedger, amount: int) -> str:
    with pytest.raises(ValueError) as exc:
        ledger.unfreeze(amount)
    return str(exc.value)


@when(parsers.parse('尝试退款补偿 "{refund_id}" 金额 {amount:d} 分'), target_fixture="rejection")
def attempt_refund(ledger: BalanceLedger, refund_id: str, amount: int) -> str:
    with pytest.raises(ValueError) as exc:
        ledger.refund(refund_id, amount)
    return str(exc.value)


@then(parsers.parse('操作应被拒绝且原因为 "{reason}"'))
def check_rejection(rejection: str, reason: str) -> None:
    assert rejection == reason


@then(parsers.parse("账户余额应为 {expected:d} 分"))
def check_balance(ledger: BalanceLedger, expected: int) -> None:
    assert ledger.balance == expected


@then(parsers.parse("冻结金额应为 {expected:d} 分"))
def check_frozen_amount(ledger: BalanceLedger, expected: int) -> None:
    assert ledger.frozen_amount == expected


@then(parsers.parse("可用余额应为 {expected:d} 分"))
def check_available_balance(ledger: BalanceLedger, expected: int) -> None:
    assert ledger.available == expected


@then(parsers.parse("待补偿扣减额应为 {expected:d} 分"))
def check_net_deducted(ledger: BalanceLedger, expected: int) -> None:
    assert ledger.net_deducted == expected
