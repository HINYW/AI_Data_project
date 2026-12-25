INSERT OVERWRITE TABLE dws_trade_user_di PARTITION (dt = '2026-01-15')
SELECT COALESCE(o.user_id, p.user_id) AS user_id,
       COALESCE(o.order_count, 0) AS order_count,
       CASE WHEN p.user_id IS NULL THEN 0 ELSE 1 END AS has_pay,
       COALESCE(p.pay_cents, 0) AS pay_cents
FROM (
    SELECT user_id, COUNT(DISTINCT order_id) AS order_count
    FROM ods_order_info WHERE order_dt = '2026-01-15'
    GROUP BY user_id
) o
FULL OUTER JOIN (
    SELECT user_id, SUM(amount_cents) AS pay_cents
    FROM dwd_trade_payment WHERE dt = '2026-01-15'
    GROUP BY user_id
) p ON o.user_id = p.user_id;
