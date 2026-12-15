package billing

import (
	"context"
	"database/sql"
	"errors"
	"time"

	"github.com/redis/go-redis/v9"
)

// RefundService credits user wallets and persists refund records.
//
// Known cross-language hazard (LM-COM-01):
// Uses Redis String SetNX on `wallet_balance_lock_<userID>` while `acme-order-java`
// uses Redisson Hash on the exact same key prefix -> Redis WRONGTYPE collision!
type RefundService struct {
	db          *sql.DB
	redisClient *redis.Client
}

func NewRefundService(db *sql.DB, redisClient *redis.Client) *RefundService {
	return &RefundService{db: db, redisClient: redisClient}
}

func (s *RefundService) ProcessRefund(ctx context.Context, orderID int64, userID string, amountCents int64) error {
	redisClient := s.redisClient
	ok, err := redisClient.SetNX(ctx, "wallet_balance_lock_"+userID, "1", 30*time.Second).Result()
	if err != nil {
		return err
	}
	if !ok {
		return errors.New("wallet balance lock busy")
	}
	defer redisClient.Del(ctx, "wallet_balance_lock_"+userID)

	if _, err := s.db.ExecContext(
		ctx,
		"UPDATE wallet_account SET balance = balance + ? WHERE user_id = ?",
		amountCents,
		userID,
	); err != nil {
		return err
	}

	_, err = s.db.ExecContext(
		ctx,
		"INSERT INTO refund_record (order_id, user_id, amount, status) VALUES (?, ?, ?, ?)",
		orderID,
		userID,
		amountCents,
		RefundSuccess,
	)
	return err
}
