package com.acmeshop.order.job;

import com.acmeshop.order.enums.OrderStatusEnum;
import com.xxl.job.core.handler.annotation.XxlJob;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * Active scheduled job ([E1 RUNNING]) that closes unpaid expired orders.
 */
@Component
public class OrderAutoCancelJob {

    private final JdbcTemplate jdbcTemplate;

    public OrderAutoCancelJob(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @XxlJob("OrderAutoCancelJob")
    public int closeExpiredOrders() {
        return jdbcTemplate.update(
            "UPDATE orders SET status = ? WHERE status = ? AND expire_at < NOW()",
            OrderStatusEnum.CLOSED.getCode(),
            OrderStatusEnum.PENDING.getCode()
        );
    }
}
