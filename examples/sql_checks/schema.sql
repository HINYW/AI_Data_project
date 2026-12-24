CREATE TABLE IF NOT EXISTS dwd_trade_payment (
  payment_id STRING,
  amount_cents BIGINT
) PARTITIONED BY (dt STRING) STORED AS ORC;
