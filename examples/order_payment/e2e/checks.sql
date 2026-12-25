-- 单日概览，要求恰好一行，金额以分为单位。
SELECT order_count, order_users, pay_users, pay_cents, conversion_pct
FROM ads_trade_overview_di WHERE dt = '2026-01-15';

SELECT COUNT(*) - COUNT(DISTINCT payment_id) AS duplicate_payments,
       COUNT(CASE WHEN payment_id IS NULL OR user_id IS NULL OR pay_dt IS NULL
                  OR amount_cents IS NULL THEN 1 END) AS missing_fields
FROM dwd_trade_payment WHERE dt = '2026-01-15';

-- 按流水独立复核金额，与上方概览比较。
SELECT COALESCE(SUM(amount_cents), 0) AS source_cents
FROM (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
) payments
WHERE pay_dt = '2026-01-15' AND status = 'success';
