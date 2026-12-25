-- DEMO-AGENT-001 · Spark SQL · 需求及设计 v1 · 2026-01-15
-- 必须先完整获取本条结果，与 init.sql 第 5 条核对笔数和分金额。空日也需核对。
SELECT COUNT(*) AS success_count,
       COALESCE(SUM(CAST(amount_cents AS DECIMAL(38,0))), 0) AS pay_cents,
       ASSERT_TRUE(COUNT(*) = COUNT(DISTINCT payment_id)
                   AND COUNT(*) = COUNT(CASE WHEN pay_dt = DATE '2026-01-15'
                                             AND user_id IS NOT NULL
                                             AND amount_cents IS NOT NULL THEN 1 END),
                   'Invalid DWD keys or date') AS valid_partition
FROM dwd_trade_payment
WHERE dt = '2026-01-15';

-- 各侧先汇总到用户日，再按日和用户 1:1 全外关联。仅缺侧补零，ANSI 模式阻断溢出。
WITH orders AS (
    SELECT order_dt AS event_dt, user_id, COUNT(DISTINCT order_id) AS order_count
    FROM ods_order_info
    WHERE order_dt = DATE '2026-01-15'
    GROUP BY order_dt, user_id
),
payments AS (
    SELECT pay_dt AS event_dt, user_id,
           SUM(CAST(amount_cents AS DECIMAL(38,0))) AS pay_cents
    FROM dwd_trade_payment
    WHERE dt = '2026-01-15'
    GROUP BY pay_dt, user_id
)
INSERT OVERWRITE TABLE dws_trade_user_di PARTITION (dt = '2026-01-15')
SELECT COALESCE(o.user_id, p.user_id) AS user_id,
       COALESCE(o.order_count, CAST(0 AS BIGINT)) AS order_count,
       CAST(CASE WHEN p.user_id IS NULL THEN 0 ELSE 1 END AS TINYINT) AS has_pay,
       CASE WHEN p.user_id IS NULL THEN CAST(0 AS BIGINT)
            WHEN p.pay_cents BETWEEN CAST('-9223372036854775808' AS DECIMAL(38,0))
                                 AND CAST('9223372036854775807' AS DECIMAL(38,0))
            THEN CAST(p.pay_cents AS BIGINT)
            ELSE RAISE_ERROR('User payment total exceeds BIGINT') END AS pay_cents
FROM orders o
FULL OUTER JOIN payments p ON o.event_dt = p.event_dt AND o.user_id = p.user_id;
