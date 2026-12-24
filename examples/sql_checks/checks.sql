SELECT payment_id, COUNT(*) AS payment_count
FROM dwd_trade_payment
WHERE dt = '2026-01-15'
GROUP BY payment_id
HAVING COUNT(*) > 1;
