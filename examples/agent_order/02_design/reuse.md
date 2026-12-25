# 复用分析 · DEMO-AGENT-001 模型设计 v1

依据已批准的需求分析 `v0001-c15a3b3ed1ff` 和虚构订单知识目录，复用三种模型定义。没有企业目录、已运行脚本或存量数据的证据，物理复用与重复建设风险均待核实。

| 候选 | 采用方式 | 复用条件与限制 |
| --- | --- | --- |
| dwd_trade_payment | 沿用四个事件字段，补充物理分区 dt | 必须先全输入判冲突，再按成功支付日筛选，payment_id 全局唯一。用户来自全期订单，原订单映射可经源流水追溯。无失败事件、退款或订单明细，不能用于算失败率、净额或商品分析 |
| dws_trade_user_di | 沿用用户日五列 | 必须覆盖仅下单、仅支付及交集用户，保留 order_count 与 has_pay 以重建分子分母。若只保留当天订单用户会漏掉支付历史订单者 |
| ads_trade_overview_di | 沿用全站日六列 | 仅用于全站每日毛额和同日用户转化。不能还原用户明细、地区、渠道或跨日去重人数 |
| dim_user | 不建、不关联 | 输入只有当前用户属性，无历史有效期。本次无需属性维度，后续按交易时点分析须先补历史来源 |

**额外复核。** 三表将去重、用户集合和消费结果分开，可逐层定位重复支付或漏算用户。代价是新增两层中间存储及重算依赖。仅一张报表时可减少物化层次，但会失去可独立核对的支付事件和用户交集。建议本次演练保留三层。正式使用前核实表名占用、负责人、覆盖日期、键与冲突规则、金额单位、分区及保留期，等价存量优先沿用，不直接覆盖同名表。

**直接依赖。** DWD 读取 ods_payment_info 和 ods_order_info 获取事件与用户。DWS 读取 DWD 及 ods_order_info 的下单信息，后者依据 config/quality_rules.toml 的 demo_sources 例外，无需重复建设订单事实表。ADS 只读取 DWS。生产环境须重新核实公共订单事实及跨层依据。

**扫描风险。** 样例四个订单号各一行，六次支付上报对应五个流水号，P2 占上报的 2/6。全量冲突检查和全期订单映射不能简单按当日截断。生产规模、分区布局及热点未知，需另查裁剪、交换和倾斜，不预设广播策略。

## 知识依据

下表每个 id 版本均为 1.0。路径相对项目根目录，登记于 knowledge/catalog.toml。示例范围仅限此次虚构演练。

| id | 范围 | 来源 |
| --- | --- | --- |
| warehouse_layers | project | docs/技术决策记录.md#007 |
| column_naming | project | docs/技术决策记录.md#012 |
| data_security | project | docs/技术决策记录.md#008、009 |
| dimensional_modeling、table_naming、data_types、sql_performance | example:order_payment | examples/order_payment/README.md |
| models、glossary、metrics | example:order_payment | examples/order_payment/README.md |
| word_roots、metadata、lineage | example:order_payment | examples/order_payment/input.json |
| spark | example:order_payment | config/dialects/spark.toml |
