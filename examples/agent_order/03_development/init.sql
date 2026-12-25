-- DEMO-AGENT-001 · Spark SQL · 需求及设计 v1 · 2026-01-15
-- 建表依据 ../02_design/schema.sql。此处只有每批必跑的只读检查。
-- 调度端依次完整取回每条结果，任一失败立即停止，所有步骤绑定同一份完整输入。

-- 1. 全期订单必须一单一行，来源约定日期为 DATE。
SELECT COUNT(*) AS order_count,
       ASSERT_TRUE(COUNT(*) = COUNT(DISTINCT order_id)
                   AND COUNT(*) = COUNT(CASE WHEN TRIM(order_id) <> ''
                                             AND TRIM(user_id) <> ''
                                             AND order_dt IS NOT NULL THEN 1 END),
                   'Missing order fields or non-unique order_id') AS valid_orders
FROM ods_order_info;

-- 2. 原始上报全量检查。读取前应按已批字段类型无损装载，金额为 BIGINT 分。
SELECT COUNT(*) AS raw_count,
       COUNT(DISTINCT payment_id) AS payment_count,
       ASSERT_TRUE(COUNT(*) = COUNT(CASE WHEN TRIM(payment_id) <> ''
                                           AND TRIM(order_id) <> ''
                                           AND TRIM(status) <> ''
                                           AND pay_dt IS NOT NULL
                                           AND amount_cents IS NOT NULL THEN 1 END),
                   'Missing payment fields') AS valid_payments
FROM ods_payment_info;

-- 3. 全输入按五列折叠重复。出现多个不同版本的流水必须列出并阻断，禁止先筛日期或状态。
WITH variants AS (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
)
SELECT payment_id, COUNT(*) AS variant_count
FROM variants
GROUP BY payment_id
HAVING COUNT(*) > 1;

-- 4. 无论诊断结果是否显示，冲突都会触发断言。
WITH variants AS (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
)
SELECT ASSERT_TRUE(COUNT(*) = COUNT(DISTINCT payment_id),
                   'Conflicting reports for payment_id') AS no_conflict
FROM variants;

-- 5. 当日去重成功流水对全期订单为 N:1，左关联检测缺失归属。
WITH events AS (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
)
SELECT COUNT(*) AS success_count,
       COUNT(DISTINCT o.user_id) AS pay_users,
       COALESCE(SUM(CAST(p.amount_cents AS DECIMAL(38,0))), 0) AS pay_cents,
       ASSERT_TRUE(COUNT(*) = COUNT(o.user_id), 'Missing payment owner') AS valid_owners
FROM events p
LEFT JOIN ods_order_info o ON p.order_id = o.order_id
WHERE p.pay_dt = DATE '2026-01-15' AND p.status = 'success';

-- 6. 当日订单基线与全期订单映射分开核对。
SELECT COUNT(DISTINCT order_id) AS order_count, COUNT(DISTINCT user_id) AS order_users
FROM ods_order_info
WHERE order_dt = DATE '2026-01-15';
