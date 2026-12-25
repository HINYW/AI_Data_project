-- DEMO-AGENT-001 · Spark SQL · 需求及设计 v1 · 2026-01-15
-- 首先检查 DWS 分区。调度端核对订单笔数、下单人数与金额，检查失败禁止继续。
SELECT COUNT(*) AS user_count,
       COALESCE(SUM(order_count), 0) AS order_count,
       COUNT(CASE WHEN order_count > 0 THEN 1 END) AS order_users,
       COUNT(CASE WHEN has_pay = 1 THEN 1 END) AS pay_users,
       COALESCE(SUM(CAST(pay_cents AS DECIMAL(38,0))), 0) AS pay_cents,
       ASSERT_TRUE(COUNT(*) = COUNT(DISTINCT user_id)
                   AND COUNT(*) = COUNT(CASE WHEN order_count >= 0
                                             AND has_pay IN (0, 1)
                                             AND (has_pay = 1 OR pay_cents = 0)
                                             AND (has_pay = 1 OR order_count > 0)
                                             AND pay_cents IS NOT NULL THEN 1 END),
                   'Invalid DWS user partition') AS valid_partition
FROM dws_trade_user_di
WHERE dt = '2026-01-15';

-- 无分组聚合保证完整空日仍有一行。交集只用于分子。
WITH totals AS (
    SELECT COUNT(*) AS user_count,
           COALESCE(SUM(order_count), 0) AS order_count,
           COUNT(CASE WHEN order_count > 0 THEN 1 END) AS order_users,
           COUNT(CASE WHEN has_pay = 1 THEN 1 END) AS pay_users,
           SUM(CAST(pay_cents AS DECIMAL(38,0))) AS pay_cents,
           COUNT(CASE WHEN order_count > 0 AND has_pay = 1 THEN 1 END) AS converted_users
    FROM dws_trade_user_di
    WHERE dt = '2026-01-15'
)
INSERT OVERWRITE TABLE ads_trade_overview_di PARTITION (dt = '2026-01-15')
SELECT order_count AS order_count,
       order_users AS order_users,
       pay_users AS pay_users,
       CASE WHEN user_count = 0 THEN CAST(0 AS BIGINT)
            WHEN pay_cents BETWEEN CAST('-9223372036854775808' AS DECIMAL(38,0))
                               AND CAST('9223372036854775807' AS DECIMAL(38,0))
            THEN CAST(pay_cents AS BIGINT)
            ELSE RAISE_ERROR('Site payment total exceeds BIGINT') END AS pay_cents,
       CASE WHEN order_users = 0 THEN CAST(NULL AS DECIMAL(7,2))
            ELSE CAST(ROUND(CAST(converted_users AS DECIMAL(19,0)) * CAST(100 AS DECIMAL(3,0))
                            / CAST(order_users AS DECIMAL(19,0)), 2) AS DECIMAL(7,2))
       END AS conversion_pct
FROM totals;
