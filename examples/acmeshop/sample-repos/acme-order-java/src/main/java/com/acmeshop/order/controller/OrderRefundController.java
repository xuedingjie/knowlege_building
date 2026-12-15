package com.acmeshop.order.controller;

import com.acmeshop.order.service.OrderRefundService;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * HTTP entrypoint for customer and support-initiated partial refunds.
 */
@RestController
@RequestMapping("/order")
public class OrderRefundController {

    private final OrderRefundService orderRefundService;

    public OrderRefundController(OrderRefundService orderRefundService) {
        this.orderRefundService = orderRefundService;
    }

    @PostMapping("/refund")
    public RefundApiResponse applyPartialRefund(@RequestBody PartialRefundCommand command) {
        boolean accepted = orderRefundService.processPartialRefund(
            command.orderId(),
            command.userId(),
            command.refundAmountCents(),
            command.rebateDeductionCents()
        );
        return new RefundApiResponse(accepted ? "OK" : "LOCK_BUSY", command.orderId());
    }

    public record PartialRefundCommand(
        long orderId,
        String userId,
        long refundAmountCents,
        long rebateDeductionCents
    ) {}

    public record RefundApiResponse(String code, long orderId) {}
}
