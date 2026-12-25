-- DEMO-AGENT-001 模型设计 v1。仅供静态评阅，Spark 的 Hive 兼容表。
CREATE TABLE dwd_trade_payment (
    payment_id STRING,
    user_id STRING,
    pay_dt DATE,
    amount_cents BIGINT
)
PARTITIONED BY (dt STRING)
STORED AS PARQUET;

CREATE TABLE dws_trade_user_di (
    user_id STRING,
    order_count BIGINT,
    has_pay TINYINT,
    pay_cents BIGINT
)
PARTITIONED BY (dt STRING)
STORED AS PARQUET;

CREATE TABLE ads_trade_overview_di (
    order_count BIGINT,
    order_users BIGINT,
    pay_users BIGINT,
    pay_cents BIGINT,
    conversion_pct DECIMAL(7,2)
)
PARTITIONED BY (dt STRING)
STORED AS PARQUET;
