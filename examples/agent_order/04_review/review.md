# 独立质量检查 · DEMO-AGENT-001

v1 · 运行 `v0001-90353407e70f` · 提请人工审核

**建议提交人审。** 本次虚构订单单日离线审查未发现阻断项或高风险缺陷。[两项未关闭提醒](issues.json)涉及全输入读取成本和外部调度保障。均需在实际运行前核实。本报告不批准阶段，也不证明数据已通过验收。

## 检查范围

复核人 quality-reviewer 未参与 model-developer 的开发。按启动修订 11 核对两份输入与三阶段共 16 份文件的摘要，和已批 v1 记录一致。依据如下，后文行号相对于对应版本。

- [原始口径](../../order_payment/README.md)第 3、7–9 行和[输入](../../order_payment/input.json)第 2、8–32 行，2026-01-15 北京时间，虚构订单 order_payment。
- [需求分析 v1](../01_analysis/metrics.json) · v0001-c15a3b3ed1ff，批准修订 4。
- [设计 v1](../02_design/design.md) · v0001-06d9e7025116，批准修订 7。含 [schema.sql](../02_design/schema.sql) 与 [reuse.md](../02_design/reuse.md)。
- [开发 v1](../03_development/implementation.md) · v0001-38a21634a6c7，批准修订 10。下文简写为 [init](../03_development/init.sql)、[DWD](../03_development/dwd_trade_payment.sql)、[DWS](../03_development/dws_trade_user_di.sql)、[ADS](../03_development/ads_trade_overview_di.sql)、[调度](../03_development/schedule.md)。

通过项目虚拟环境运行 check_knowledge.py（quality-reviewer、spark、demo），调用 validators.artifact_checker.preview 重新检查设计和开发整批文件。SQLGlot 30.41.0 两批结果均与已批记录一致，无静态规则命中。另用 Python 从原始 JSON 独立复算预期，人工逐段核对 SQL。未连接数据库、执行 SQL 或启动调度。

## 检查证据

### 业务口径与反例

订单 A、B 同属 U1，C 属 U2，D 属 U3。6 条支付上报中 P2 完全重复，折叠后为 5 个事件。P3 失败，P5 次日支付。当日仅 P1、P2、P4 成功，U1 两笔合计 10000 分，U3 一笔 5000 分，U2 仅下单。独立复算得到 **4 单、3 人下单、2 人支付、毛额 15000 分、交集 2 人、转化率 66.67%**。与需求一致，以下仅为反例推演。

- 不折叠 P2 多计 6000 分，误得 21000 分。若第二条 P2 改为失败，全输入会检出两个不同版本，按调度应在写前停止。不同编号即使等额也分别保留。
- A 的两笔支付关联两条商品明细产生四行，全站误得 25000 分。计入失败 P3 则误得 23000 分，扣当日退款会误得 14000 分。脚本均避免了这些路径。
- 次日仅 P5 支付历史订单 B，推演为 0 单、0 人下单、1 人支付、2000 分、转化率 NULL。完整空日为四个零及 NULL。仅下单无支付时转化率为 0.00%。这些情况未改动本次写入日期。
- 同批重复追加会使 3 行支付变成 6 行，毛额翻倍至 30000 分。静态覆盖限定同一日。能否清除旧空日残留及失败恢复仍需验证。

### 逐条规则

依据 config/quality_rules.toml 的 offline_static 配置。表中等级指规则命中后的处理级别。DQ 三项没有实测证据，不能据此判为通过或认定已发生缺陷。

| 规则编号 | 结论与等级 | 文件及位置 | 证据和影响 | 异常时返工阶段 |
| --- | --- | --- | --- | --- |
| SQL001 | 静态未命中 · block | schema.sql:2–28，init:6–60，DWD:3–14，DWS:3–37，ADS:3–42 | 三条建表、十一条开发语句均可解析。Spark 版本、断言函数、ANSI 和溢出行为待实测 | 设计或开发，按所在文件 |
| SQL002 | 未命中 · warning | DWD:8–11，DWS:28–35，ADS:30–41 | 逐列投影，COUNT(*) 只计行 | 开发 |
| SQL003 | 已知分区符合 · high | DWS:11,24，ADS:16,27，调度:10 | 直接限定 dt。两张 ODS 分区元数据不足，不能据此断定缺少必要过滤 | 开发 |
| SQL004 | 未命中 · high | init:6–12,49–55，DWD:13，DWS:14–25,37 | 订单唯一使支付查用户为多对一。两侧按日及用户各自聚合后全外关联，匹配时一对一，保留单侧用户 | 开发 |
| NAM001 | 未命中 · block | schema.sql:2,11,20 | 三个目标名前缀及日周期与样例规范相符 | 设计 |
| NAM002 | 未命中 · block | schema.sql:3–8,12–17,21–27 | 13 个业务列和三个 dt 均可按登记词根拆分 | 设计 |
| MOD001 | 未命中 · block | DWD:5,13，DWS:16,23，ADS:26 | DWD 从 ODS 取数，DWS 读取 DWD，直读订单限 demo_sources 例外，ADS 只取 DWS | 开发 |
| MOD002 | 人工一致 · block | design.md:15–17，DWD:3–14，DWS:18,25,37，ADS:19–29 | 成功流水 → 用户日并集 → 全站日。无分组聚合保证完整空日有一行 | 实现偏差回开发，粒度变更回设计 |
| MOD003 | 样例范围无重复 · warning | reuse.md:3–14，调度:8 | 三层分别支持支付追溯、用户交集和报表，没有新增用户维表。生产物理存量未核实 | 设计 |
| DEV001 | 未见偏差 · block | design.md:25–29，DWS:27–37，ADS:20–42 | 4、4、5 个业务列按 DDL 顺序输出，分区另列。金额整数分放宽后检查范围，转化先判零再取交集占比 | 开发 |
| SEC001 | 静态范围合规 · block | DWD:7，DWS:27，ADS:29，调度:7–10 | 仅三个已批目标的单日覆盖。无全表覆盖、外部路径或连接凭据，冲突键须受控 | 开发 |
| DQ001 | 待实测 · block | init:6–12,25–42，DWS:5–11，ADS:8–16 | 原始重复与冲突分开。复验支付键、用户日键无重复，ADS 当日恰好一行 | 验证定位来源或开发 |
| DQ002 | 待实测 · block | init:7–23,49–55，DWS:5–9，ADS:8–14,38 | 必填缺失和成功流水无归属应停止。复验非空约束，零分母仅允许转化率为空 | 验证定位来源或开发 |
| DQ003 | 待实测 · block | init:49–55，DWS:3–11，ADS:3–7，调度:17–19 | 由去重成功支付独立核对三层，预期各 15000 分，层间允许差额 0 分 | 验证定位来源或开发 |

## 放行建议

需求口径无阻断歧义，设计覆盖本次粒度，脚本与设计相符。当前没有建议立即退回的阶段。两项补充发现均为 warning，未套用不匹配的规则号。

1. 订单 4 行、支付 6 行，最热流水 P2 占 2/6。全输入检查多次去重，生产规模、裁剪与交换成本未知。不能只取当日订单优化。详见问题清单的扫描复验条件。
2. 预检、对账和三表恢复依赖外部调度。若跳过 init，冲突流水可能按不同版本落入 DWD，缺少订单的支付也可能被内联丢弃。调度说明已要求同一快照、逐条取回、异常停止，执行保障尚待证实。

建议主会话提交用户审核。获批准后才可准备数据验证。未取得对应版本的执行证据前，保留三项 DQ 待验证状态，不得发布。

## 知识依据

按 knowledge/catalog.toml 选取，示例只用于虚构演练。

| id | 版本 | 范围 | 来源 |
| --- | --- | --- | --- |
| warehouse_layers、column_naming、data_security | 1.0 | project | docs/技术决策记录.md 第 007、012、008–009 项，依次对应 |
| dimensional_modeling、table_naming、data_types、sql_development、sql_performance、models、metrics | 1.0 | example:order_payment | examples/order_payment/README.md |
| data_quality | 1.1 | example:order_payment | examples/order_payment/README.md |
| word_roots、metadata、lineage | 1.0 | example:order_payment | examples/order_payment/input.json |
| spark | 1.0 | example:order_payment | config/dialects/spark.toml |
