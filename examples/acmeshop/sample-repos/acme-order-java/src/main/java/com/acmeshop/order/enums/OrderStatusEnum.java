package com.acmeshop.order.enums;

/**
 * Canonical order lifecycle status codes persisted in `orders.status`.
 */
public enum OrderStatusEnum {
    PENDING(10, "Pending Payment"),
    PAID(20, "Paid"),
    PARTIAL_REFUNDED(30, "Partial Refunded"),
    CLOSED(40, "Closed");

    private final int code;
    private final String label;

    OrderStatusEnum(int code, String label) {
        this.code = code;
        this.label = label;
    }

    public int getCode() {
        return code;
    }

    public String getLabel() {
        return label;
    }
}
