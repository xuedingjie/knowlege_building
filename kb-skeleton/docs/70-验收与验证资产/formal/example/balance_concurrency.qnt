// 模拟三个服务并发扣减账户可用余额，金额单位为分。
// 两个入口共用冻结、解冻、退款、锁过期和无锁读取动作。
// step_guarded 在扣减提交时原子校验当前可用余额，step_unguarded 按读取快照扣减。
module balance_concurrency {
  type Writer = str
  pure val initialBalance = 1000
  pure val refundAmount = 100

  var balance: int
  var frozenAmount: int
  var deducted: int
  var refunded: int

  // 空字符串表示未持锁或锁已过期。锁过期后，在途写入方仍可提交。
  var lockOwner: Writer
  var inFlight: Set[Writer]
  var stagedNet: Writer -> int

  val available = balance - frozenAmount

  action init = all {
    balance' = initialBalance,
    frozenAmount' = 200,
    deducted' = 0,
    refunded' = 0,
    lockOwner' = "",
    inFlight' = Set(),
    stagedNet' = Map("java" -> 0, "go" -> 0, "php" -> 0),
  }

  // takeLock 为真时先取得共享 Redis 字符串锁，随后记录可用余额快照。
  action readBalance(w: Writer, takeLock: bool): bool = all {
    not(inFlight.contains(w)),
    not(takeLock) or lockOwner == "",
    lockOwner' = if (takeLock) w else lockOwner,
    inFlight' = inFlight.union(Set(w)),
    stagedNet' = stagedNet.set(w, available),
    balance' = balance,
    frozenAmount' = frozenAmount,
    deducted' = deducted,
    refunded' = refunded,
  }

  action lockExpire: bool = all {
    lockOwner != "",
    lockOwner' = "",
    balance' = balance,
    frozenAmount' = frozenAmount,
    deducted' = deducted,
    refunded' = refunded,
    inFlight' = inFlight,
    stagedNet' = stagedNet,
  }

  // 正数冻结，负数解冻。变更后的冻结额必须介于零和当前账户余额之间。
  action changeFrozen(delta: int): bool = all {
    0 <= frozenAmount + delta,
    frozenAmount + delta <= balance,
    frozenAmount' = frozenAmount + delta,
    balance' = balance,
    deducted' = deducted,
    refunded' = refunded,
    lockOwner' = lockOwner,
    inFlight' = inFlight,
    stagedNet' = stagedNet,
  }

  // 用一笔固定退款展示补偿，成功后该流水不可再次入账。
  action refundCompensation: bool = all {
    refunded == 0,
    deducted >= refundAmount,
    balance' = balance + refundAmount,
    refunded' = refundAmount,
    frozenAmount' = frozenAmount,
    deducted' = deducted,
    lockOwner' = lockOwner,
    inFlight' = inFlight,
    stagedNet' = stagedNet,
  }

  // 启用 CAS 时，可用余额检查和扣减在同一次原子提交中完成。
  action commitDeduction(w: Writer, amount: int, useCas: bool): bool = all {
    inFlight.contains(w),
    amount > 0,
    stagedNet.get(w) >= amount,
    not(useCas) or available >= amount,
    balance' = balance - amount,
    deducted' = deducted + amount,
    frozenAmount' = frozenAmount,
    refunded' = refunded,
    inFlight' = inFlight.exclude(Set(w)),
    lockOwner' = if (lockOwner == w) "" else lockOwner,
    stagedNet' = stagedNet,
  }

  // 放弃在途写入，例如扣减条件失效时释放当前写入方持有的锁。
  action abortWrite(w: Writer): bool = all {
    inFlight.contains(w),
    inFlight' = inFlight.exclude(Set(w)),
    lockOwner' = if (lockOwner == w) "" else lockOwner,
    balance' = balance,
    frozenAmount' = frozenAmount,
    deducted' = deducted,
    refunded' = refunded,
    stagedNet' = stagedNet,
  }

  action advance(useCas: bool): bool = any {
    nondet w = oneOf(Set("java", "go", "php"))
    readBalance(w, true),
    lockExpire,
    nondet w = oneOf(Set("go", "java"))
    readBalance(w, false),
    changeFrozen(200),
    changeFrozen(-200),
    refundCompensation,
    nondet w = oneOf(Set("java", "go", "php"))
    nondet amount = oneOf(Set(300, 500, 800))
    commitDeduction(w, amount, useCas),
    nondet w = oneOf(Set("java", "go", "php"))
    abortWrite(w),
  }

  action step_guarded = advance(true)
  action step_unguarded = advance(false)
  action step = step_guarded

  val inv_non_negative = 0 <= frozenAmount and frozenAmount <= balance
  val inv_conservation = balance + deducted == initialBalance + refunded
  val inv_refund_limit = 0 <= refunded and refunded <= deducted
  val inv_safety = inv_non_negative and inv_conservation and inv_refund_limit
}
