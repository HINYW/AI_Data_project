-- 仅用于静态规则演练，未实现业务去重、状态和金额口径。
INSERT OVERWRITE TABLE dwd_trade_payment PARTITION (dt = '2026-01-15')
SELECT payment_id, amount_cents
FROM ods_payment_info
WHERE pay_dt = '2026-01-15';
