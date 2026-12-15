package com.acmeshop.order.client;

import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;

/**
 * Cross-repo Feign client targeting the Go billing service (`acme-billing-go`).
 */
@FeignClient(name = "acme-billing-go")
public interface BillingFeignClient {

    @PostMapping("/billing/refund")
    BillingRefundReply executeWalletRefund(@RequestBody BillingRefundPayload payload);

    record BillingRefundPayload(long orderId, String userId, long amountCents) {}

    record BillingRefundReply(int status, String refundNo) {}
}
