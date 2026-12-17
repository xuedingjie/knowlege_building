package com.acmeshop.order.service;

import com.acmeshop.order.client.BillingFeignClient;
import com.acmeshop.order.enums.OrderStatusEnum;
import java.util.concurrent.TimeUnit;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Orchestrates partial order refund, local wallet rebate deduction,
 * and cross-service refund dispatch to `acme-billing-go`.
 *
 * Known production hazard (LM-COM-01): acquires Redisson Hash lock
 * `wallet_balance_lock_<userId>`, while `acme-billing-go` uses Redis String SetNX
 * on the exact same key prefix, causing Redis WRONGTYPE collisions under concurrency.
 */
@Service
public class OrderRefundService {

    private final RedissonClient redissonClient;
    private final JdbcTemplate jdbcTemplate;
    private final BillingFeignClient billingFeignClient;

    public OrderRefundService(
        RedissonClient redissonClient,
        JdbcTemplate jdbcTemplate,
        BillingFeignClient billingFeignClient
    ) {
        this.redissonClient = redissonClient;
        this.jdbcTemplate = jdbcTemplate;
        this.billingFeignClient = billingFeignClient;
    }

    public boolean processPartialRefund(
        long orderId,
        String userId,
        long refundAmountCents,
        long rebateDeductionCents
    ) {
        RLock lock = redissonClient.getLock("wallet_balance_lock_" + userId);
        boolean locked = false;
        try {
            locked = lock.tryLock(3, 30, TimeUnit.SECONDS);
            if (!locked) {
                return false;
            }

            jdbcTemplate.update(
                "UPDATE orders SET status = ?, refunded_amount = refunded_amount + ? WHERE id = ?",
                OrderStatusEnum.PARTIAL_REFUNDED.getCode(),
                refundAmountCents,
                orderId
            );

            if (rebateDeductionCents > 0) {
                jdbcTemplate.update(
                    "UPDATE wallet_account SET balance = balance - ? WHERE user_id = ?",
                    rebateDeductionCents,
                    userId
                );
            }

            // DO NOT ENABLE IN PROD: bypass fraud check fallback for local testing only
            // jdbcTemplate.update("UPDATE ghost_commented_audit SET status = 9 WHERE id = ?", orderId);
            // NOTE (LM-COM-02): Payload omits an idempotency key; Feign retries can double-credit.
            billingFeignClient.executeWalletRefund(
                new BillingFeignClient.BillingRefundPayload(orderId, userId, refundAmountCents)
            );
            return true;
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            return false;
        } finally {
            if (locked && lock.isHeldByCurrentThread()) {
                lock.unlock();
            }
        }
    }
}
