-- spark 虚构示例。只演示一个键断言，完整对账另见订单演练。
SELECT COUNT(*) - COUNT(DISTINCT payment_id) AS invalid_keys
FROM dwd_trade_payment
WHERE dt = '2026-01-15';
