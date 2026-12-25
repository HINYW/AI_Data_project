-- DEMO-AGENT-001 · Spark SQL · 需求及设计 v1 · 2026-01-15
-- 仅在同一快照的 init.sql 检查全部成功后执行。拆分支付保留各自流水，订单映射 N:1。
WITH events AS (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
)
INSERT OVERWRITE TABLE dwd_trade_payment PARTITION (dt = '2026-01-15')
SELECT p.payment_id AS payment_id,
       o.user_id AS user_id,
       p.pay_dt AS pay_dt,
       p.amount_cents AS amount_cents
FROM events p
JOIN ods_order_info o ON p.order_id = o.order_id
WHERE p.pay_dt = DATE '2026-01-15' AND p.status = 'success';
