-- spark 虚构示例。先核对同键不同内容、空键、单位与精度，任一异常须停止。
INSERT OVERWRITE TABLE dwd_trade_payment PARTITION (dt='2026-01-15')
SELECT DISTINCT payment_id, CAST(amount_cents AS DECIMAL(18,0)) AS amount_cents
FROM ods_payment_info
WHERE pay_dt = '2026-01-15' AND status = 'success';
