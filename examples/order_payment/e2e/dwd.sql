INSERT OVERWRITE TABLE dwd_trade_payment PARTITION (dt = '2026-01-15')
SELECT p.payment_id, o.user_id, p.pay_dt, p.amount_cents
FROM (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
) p
JOIN ods_order_info o ON p.order_id = o.order_id
WHERE p.status = 'success' AND p.pay_dt = '2026-01-15';
