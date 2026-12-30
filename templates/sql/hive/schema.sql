-- hive 虚构示例，仅供离线预检。不指定物理路径。
CREATE TABLE dwd_trade_payment (
    payment_id STRING,
    amount_cents DECIMAL(18,0)
) PARTITIONED BY (dt STRING) STORED AS ORC;
