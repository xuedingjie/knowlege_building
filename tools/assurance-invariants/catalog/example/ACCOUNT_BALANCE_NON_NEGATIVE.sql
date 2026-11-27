-- id: ACCOUNT_BALANCE_NON_NEGATIVE
-- name: 账户余额与冻结金额非负巡检
-- datasource: app_test
-- severity: P0
-- owner: example
-- description: 找出余额、冻结金额或可用余额小于零的账户。冻结金额为空时按零处理，零行表示通过。
SELECT
    a.account_id,
    a.balance,
    COALESCE(a.frozen_amount, 0) AS frozen_amount
FROM account_balance a
WHERE a.balance < 0
   OR COALESCE(a.frozen_amount, 0) < 0
   OR a.balance - COALESCE(a.frozen_amount, 0) < 0
