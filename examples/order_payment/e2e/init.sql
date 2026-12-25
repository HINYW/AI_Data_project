-- 前置检查应返回零行。相同流水号出现不同业务内容必须先隔离。
SELECT payment_id, COUNT(*) AS variant_count
FROM (
    SELECT DISTINCT payment_id, order_id, pay_dt, status, amount_cents
    FROM ods_payment_info
) variants
GROUP BY payment_id HAVING COUNT(*) > 1;
