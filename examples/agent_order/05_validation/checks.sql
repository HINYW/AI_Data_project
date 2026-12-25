-- DEMO-AGENT-001 · 数据验证 v1 · Spark SQL · 北京时间 2026-01-15
-- 只读。所有语句绑定同一份完整样例及对应批次。每条返回一行，按列名收集。
-- Q01、Q02 为前置条件，源质量不符须停止，不能用冲突数据继续计算。

-- Q01 全期订单的唯一归属及当日下单基线。
SELECT COUNT(*) AS src_order_rows,
       COUNT(*) - COUNT(DISTINCT order_id) AS src_order_key_errors,
       COUNT(*) - COUNT(CASE WHEN TRIM(order_id) <> '' AND TRIM(user_id) <> ''
                               AND order_dt IS NOT NULL THEN 1 END) AS src_order_missing,
       COUNT(DISTINCT CASE WHEN order_dt = DATE '2026-01-15' THEN order_id END) AS src_orders,
       COUNT(DISTINCT CASE WHEN order_dt = DATE '2026-01-15' THEN user_id END) AS src_order_users
FROM ods_order_info;

-- Q02 按全输入五列分组，折叠相同上报。每个编号只应有一种内容。
WITH variants AS (
    SELECT payment_id, order_id, pay_dt, status, amount_cents, COUNT(*) AS copies
    FROM ods_payment_info
    GROUP BY payment_id, order_id, pay_dt, status, amount_cents
),
marked AS (
    SELECT payment_id, order_id, pay_dt, status, amount_cents, copies,
           COUNT(*) OVER (PARTITION BY payment_id) AS versions
    FROM variants
)
SELECT SUM(m.copies) AS src_reports,
       SUM(m.copies - 1) AS src_repeats,
       COUNT(DISTINCT CASE WHEN m.versions > 1 THEN m.payment_id END) AS src_conflicts,
       SUM(CASE WHEN TRIM(m.payment_id) <> '' AND TRIM(m.order_id) <> ''
                 AND TRIM(m.status) <> '' AND m.pay_dt IS NOT NULL AND m.amount_cents IS NOT NULL
                THEN 0 ELSE m.copies END) AS src_payment_missing,
       COUNT(CASE WHEN m.status NOT IN ('success', 'failed') THEN 1 END) AS src_other_status,
       COUNT(CASE WHEN m.status = 'success' AND m.pay_dt = DATE '2026-01-15'
                   AND o.user_id IS NULL THEN 1 END) AS src_orphans
FROM marked m
LEFT JOIN ods_order_info o ON m.order_id = o.order_id;

-- Q03 成功毛额直接取源流水，不经订单、商品或退款。
WITH paid AS (
    SELECT payment_id, amount_cents
    FROM ods_payment_info
    WHERE status = 'success' AND pay_dt = DATE '2026-01-15'
    GROUP BY payment_id, amount_cents
)
SELECT COUNT(*) AS src_paid_events,
       SUM(CAST(amount_cents AS DECIMAL(38,0))) AS src_pay_cents
FROM paid;

-- Q04 DWD 分区与事件键。
SELECT COUNT(*) AS dwd_rows,
       COUNT(*) - COUNT(DISTINCT payment_id) AS dwd_key_errors,
       COUNT(*) - COUNT(CASE WHEN TRIM(payment_id) <> '' AND TRIM(user_id) <> ''
                               AND pay_dt = DATE '2026-01-15' AND amount_cents IS NOT NULL
                              THEN 1 END) AS dwd_invalid,
       COUNT(DISTINCT user_id) AS dwd_pay_users,
       SUM(CAST(amount_cents AS DECIMAL(38,0))) AS dwd_cents
FROM dwd_trade_payment
WHERE dt = '2026-01-15';

-- Q05 按完整事件比较多重集合，缺行、多行、金额或归属错误均留下非零差异。
WITH signed_events AS (
    SELECT p.payment_id, o.user_id, p.pay_dt, p.amount_cents, 1 AS weight
    FROM ods_payment_info p
    LEFT JOIN ods_order_info o ON p.order_id = o.order_id
    WHERE p.pay_dt = DATE '2026-01-15' AND p.status = 'success'
    GROUP BY p.payment_id, o.user_id, p.pay_dt, p.amount_cents
    UNION ALL
    SELECT payment_id, user_id, pay_dt, amount_cents, -1 AS weight
    FROM dwd_trade_payment
    WHERE dt = '2026-01-15'
),
differences AS (
    SELECT payment_id, user_id, pay_dt, amount_cents
    FROM signed_events
    GROUP BY payment_id, user_id, pay_dt, amount_cents
    HAVING SUM(weight) <> 0
)
SELECT COUNT(*) AS dwd_event_diffs FROM differences;

-- Q06 DWS 用户键、支付标记、交集与汇总。
SELECT COUNT(*) AS dws_rows,
       COUNT(*) - COUNT(DISTINCT user_id) AS dws_key_errors,
       COUNT(*) - COUNT(CASE WHEN TRIM(user_id) <> '' AND order_count >= 0
                               AND has_pay IN (0,1) AND pay_cents IS NOT NULL
                               AND (has_pay = 1 OR (order_count > 0 AND pay_cents = 0))
                              THEN 1 END) AS dws_invalid,
       SUM(order_count) AS dws_orders,
       COUNT(CASE WHEN order_count > 0 THEN 1 END) AS dws_order_users,
       COUNT(CASE WHEN has_pay = 1 THEN 1 END) AS dws_pay_users,
       COUNT(CASE WHEN order_count > 0 AND has_pay = 1 THEN 1 END) AS dws_intersection,
       SUM(CAST(pay_cents AS DECIMAL(38,0))) AS dws_cents
FROM dws_trade_user_di
WHERE dt = '2026-01-15';

-- Q07 独立从源活动纵向合并，避免复用 DWS 的全外关联。仅取成功事件产生支付标记。
WITH paid AS (
    SELECT payment_id, order_id, amount_cents
    FROM ods_payment_info
    WHERE pay_dt = DATE '2026-01-15' AND status = 'success'
    GROUP BY payment_id, order_id, amount_cents
),
activity AS (
    SELECT user_id, 1 AS placed, 0 AS paid_flag, CAST(0 AS DECIMAL(38,0)) AS cents
    FROM ods_order_info
    WHERE order_dt = DATE '2026-01-15'
    UNION ALL
    SELECT o.user_id, 0 AS placed, 1 AS paid_flag, CAST(p.amount_cents AS DECIMAL(38,0)) AS cents
    FROM paid p
    LEFT JOIN ods_order_info o ON p.order_id = o.order_id
),
per_user AS (
    SELECT user_id, SUM(placed) AS orders, MAX(paid_flag) AS has_pay, SUM(cents) AS cents
    FROM activity
    GROUP BY user_id
),
target_users AS (
    -- 保留每种内容的出现次数，避免目标重复放大源端人数。
    SELECT user_id, order_count, has_pay, pay_cents, COUNT(*) AS copies
    FROM dws_trade_user_di
    WHERE dt = '2026-01-15'
    GROUP BY user_id, order_count, has_pay, pay_cents
),
compared AS (
    SELECT s.user_id AS src_user, s.orders, s.has_pay,
           COALESCE(t.copies, 0) AS copies,
           CASE WHEN s.user_id = t.user_id AND s.orders = t.order_count
                     AND s.has_pay = t.has_pay AND s.cents = t.pay_cents
                THEN 1 ELSE 0 END AS matched_row
    FROM per_user s
    FULL OUTER JOIN target_users t ON s.user_id = t.user_id
)
SELECT COUNT(DISTINCT CASE WHEN has_pay = 1 THEN src_user END) AS src_pay_users,
       COUNT(DISTINCT CASE WHEN orders > 0 AND has_pay = 1 THEN src_user END) AS src_intersection,
       COALESCE(SUM(CASE WHEN copies = 0 THEN 1 ELSE copies - matched_row END), 0) AS dws_user_diffs
FROM compared;

-- Q08 ADS 单日仅一行，MAX 仅用于取标量，行数另断言。百分数保留两位字符串。
SELECT COUNT(*) AS ads_rows,
       COUNT(*) - COUNT(CASE WHEN order_count >= order_users AND order_users >= 0
                               AND pay_users >= 0 AND pay_cents IS NOT NULL
                               AND ((order_users = 0 AND conversion_pct IS NULL)
                                 OR (order_users > 0 AND conversion_pct BETWEEN 0 AND 100))
                              THEN 1 END) AS ads_invalid,
       MAX(order_count) AS order_count, MAX(order_users) AS order_users,
       MAX(pay_users) AS pay_users, MAX(pay_cents) AS pay_cents,
       CAST(MAX(conversion_pct) AS STRING) AS conversion_pct
FROM ads_trade_overview_di
WHERE dt = '2026-01-15';

-- Q09 仅用源样例的次日事件检查跨日与零分母，绝不读取次日目标分区。
WITH activity AS (
    SELECT user_id, 1 AS placed, 0 AS paid_flag
    FROM ods_order_info
    WHERE order_dt = DATE '2026-01-16'
    UNION ALL
    SELECT o.user_id, 0 AS placed, 1 AS paid_flag
    FROM ods_payment_info p
    JOIN ods_order_info o ON p.order_id = o.order_id
    WHERE p.pay_dt = DATE '2026-01-16' AND p.status = 'success' AND o.order_dt < p.pay_dt
),
users_by_day AS (
    SELECT user_id, MAX(placed) AS placed, MAX(paid_flag) AS paid_flag
    FROM activity
    GROUP BY user_id
)
SELECT COUNT(CASE WHEN placed = 1 THEN 1 END) AS next_order_users,
       COUNT(CASE WHEN paid_flag = 1 THEN 1 END) AS next_history_payers,
       CASE WHEN SUM(placed) = 0 THEN CAST(NULL AS STRING)
            ELSE CAST(CAST(ROUND(100.00 * SUM(placed * paid_flag) / SUM(placed), 2)
                           AS DECIMAL(7,2)) AS STRING) END AS next_reference_pct
FROM users_by_day;
