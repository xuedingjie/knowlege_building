package billing

import (
	"net/http"

	"github.com/gin-gonic/gin"
)

type refundHTTPRequest struct {
	OrderID     int64  `json:"orderId"`
	UserID      string `json:"userId"`
	AmountCents int64  `json:"amountCents"`
}

var defaultRefundService *RefundService

// RegisterRoutes exposes HTTP routes called by `acme-order-java` Feign clients.
func RegisterRoutes(r *gin.Engine, svc *RefundService) {
	defaultRefundService = svc
	r.POST("/billing/refund", HandleRefund)
}

// HandleRefund credits the user wallet and writes an audit row in `refund_record`.
func HandleRefund(c *gin.Context) {
	var req refundHTTPRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"status": RefundFailed, "error": err.Error()})
		return
	}
	if defaultRefundService == nil {
		c.JSON(http.StatusInternalServerError, gin.H{"status": RefundFailed, "error": "service unavailable"})
		return
	}
	if err := defaultRefundService.ProcessRefund(c.Request.Context(), req.OrderID, req.UserID, req.AmountCents); err != nil {
		c.JSON(http.StatusConflict, gin.H{"status": RefundFailed, "error": err.Error()})
		return
	}
	c.JSON(http.StatusOK, gin.H{"status": RefundSuccess})
}
