CREATE TABLE IF NOT EXISTS dwd_trade_payment (
    payment_id STRING, user_id STRING, pay_dt DATE, amount_cents BIGINT
) PARTITIONED BY (dt STRING) STORED AS ORC;

CREATE TABLE IF NOT EXISTS dws_trade_user_di (
    user_id STRING, order_count BIGINT, has_pay INT, pay_cents BIGINT
) PARTITIONED BY (dt STRING) STORED AS ORC;

CREATE TABLE IF NOT EXISTS ads_trade_overview_di (
    order_count BIGINT, order_users BIGINT, pay_users BIGINT,
    pay_cents BIGINT, conversion_pct DECIMAL(7,2)
) PARTITIONED BY (dt STRING) STORED AS ORC;
