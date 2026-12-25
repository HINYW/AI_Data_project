INSERT OVERWRITE TABLE ads_trade_overview_di PARTITION (dt = '2026-01-15')
SELECT COALESCE(SUM(order_count), 0) AS order_count,
       COUNT(CASE WHEN order_count > 0 THEN 1 END) AS order_users,
       COALESCE(SUM(has_pay), 0) AS pay_users,
       COALESCE(SUM(pay_cents), 0) AS pay_cents,
       CAST(CASE WHEN COUNT(CASE WHEN order_count > 0 THEN 1 END) > 0 THEN
           ROUND(100.0 * SUM(CASE WHEN order_count > 0 THEN has_pay ELSE 0 END)
                 / COUNT(CASE WHEN order_count > 0 THEN 1 END), 2)
       END AS DECIMAL(7,2)) AS conversion_pct
FROM dws_trade_user_di WHERE dt = '2026-01-15';
