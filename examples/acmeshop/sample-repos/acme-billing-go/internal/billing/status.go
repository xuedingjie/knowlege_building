package billing

// Canonical refund execution states persisted in `refund_record.status`.
const (
	RefundPending = 1
	RefundSuccess = 2
	RefundFailed  = 3
)
