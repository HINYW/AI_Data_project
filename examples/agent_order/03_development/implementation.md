# 模型开发 · DEMO-AGENT-001

v1 · 运行 `v0001-38a21634a6c7` · 已生成，待人工审核

## 设计依据

采用已批准的[需求分析 v1](../01_analysis/requirements.md)和[模型设计 v1](../02_design/design.md)，对应工作流修订 4、7。原始资料为本需求[虚构输入](../../order_payment/input.json)。[建表定义](../02_design/schema.sql)仅引用，SHA-256 为 `29f8622bf0c5d44d0e8a884f5bb8e965882856339410c7a7b35a012aaaf67ea4`。

本版使用 Spark SQL、Hive 兼容 Parquet 表和静态分区。版本未指定。北京时间业务日已由开发以 yyyy-MM-dd 字面值绑定为 2026-01-15，无待替换变量。分区列 dt 不进入查询输出。另见[调度与恢复](schedule.md)。

## 脚本清单

| 层次 | 脚本路径 | 输入依赖 | 目标分区 | 重跑与幂等策略 |
| --- | --- | --- | --- | --- |
| 初始化与批前检查 | [init.sql](init.sql) | 完整订单、支付上报 | 只读 | 每次重新取出六组检查结果，检查失败禁止写入 |
| DWD | [dwd_trade_payment.sql](dwd_trade_payment.sql) | 全期订单、支付 | 2026-01-15 | 去重后仅覆盖当日成功支付 |
| DWS | [dws_trade_user_di.sql](dws_trade_user_di.sql) | 当日下单、当日 DWD | 2026-01-15 | 两侧分别汇总后全外关联，覆盖用户日 |
| ADS | [ads_trade_overview_di.sql](ads_trade_overview_di.sql) | 当日 DWS | 2026-01-15 | 无分组聚合，覆盖全站一行 |

## 运行与恢复

- 支付以 payment_id 为键，在全输入检查所有五列的不同组合。若同号存在不同订单、日期、状态或金额，返回冲突键并触发异常。完全一致时仅取一条。先完成该检查，才可取当日 success。成功流水按订单号多对一查全期订单的用户，缺失或订单不唯一即停。两笔拆分支付分别保留，毛额不关联商品、退款或当前用户属性。
- 下单侧按 order_dt、user_id 统计不同订单，支付侧按 pay_dt、user_id 合计金额。两侧在用户日粒度按日期和用户一对一全外关联，取非空用户键。仅缺侧补零，支付存在标记按是否有成功流水计算，即使金额为零也计入。直接从 ODS 读取订单仅适用本次演练的 DWS 例外。
- 全站按用户行累加订单及金额，分别计数下单用户和支付用户。转化分子取交集，分母为下单人数。百分数以十进制运算并最终四舍五入到 DECIMAL(7,2)，零分母为空。完整空日仍输出一行，四项计数或金额取零。金额以分为单位，用 DECIMAL(38,0) 汇总，显式判断 BIGINT 范围，越界报错。要求 ANSI 模式阻断中间运算溢出。
- 所有写入仅替换一个分区。同一输入重跑须重新检查并按依赖重建。保留旧分区至验收，失败冻结发布，恢复方式见调度说明。不根据支付与下单跨日推断迟到，不扩展回补范围。

## 开发自检

按已批字段字典逐表对照，三个脚本依次输出 4、4、5 个业务字段，静态分区另计。SQLGlot 30.41.0 通过项目 Spark 整批静态预检，覆盖四份 SQL，未报告规则问题。ods_order_info 与 ods_payment_info 缺少分区元数据。MOD002 粒度、MOD003 复用仍待独立复核。DQ001 唯一性、DQ002 非空和 DQ003 金额对账均无执行证据。未连接数据库，未执行 SQL，未调度任务。

按需求 v1 对照的预期为 6 条上报、5 个流水号、当日 3 笔成功支付、4 单、3 人下单、2 人支付、15,000 分、转化率 66.67%。这些数字只供复核，未写入计算逻辑。后续还需检查冲突上报、仅支付历史订单、零分母、空日覆盖和溢出。变更 DDL 或粒度须退回设计，变更口径须退回需求分析。

## 知识依据

按 model-developer、spark、虚构演练匹配，以下条目均为 1.0，依据 knowledge/catalog.toml。示例范围不作为企业规则。

| id | 范围 | 来源 |
| --- | --- | --- |
| warehouse_layers | project | docs/技术决策记录.md#007 |
| column_naming | project | docs/技术决策记录.md#012 |
| data_security | project | docs/技术决策记录.md#008、009 |
| dimensional_modeling、table_naming、data_types、sql_development、sql_performance、models、metrics | example:order_payment | examples/order_payment/README.md |
| word_roots、metadata、lineage | example:order_payment | examples/order_payment/input.json |
| spark | example:order_payment | config/dialects/spark.toml |
