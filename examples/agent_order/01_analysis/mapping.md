# DEMO-AGENT-001 · v1 · 字段映射与核算证据

以下行号均指本需求 `00_input/input.json`。按 `00_input/README.md` 第 3、7–9 行处理。

| 指标 | 输入路径与转换 | 离线复算 |
| --- | --- | --- |
| dt | 第 2 行 $.dt，分别与 order_dt、pay_dt 比较 | 2026-01-15 |
| order_count | 第 8–13 行 $.ods_order_info 各行 order_dt 筛选后取唯一 order_id | A、B、C、D，共 4 单 |
| order_users | 同组订单按 user_id 去重 | U1 的 A、B 合计 1 人，加 U2、U3 共 3 人 |
| pay_cents | 第 21–28 行 $.ods_payment_info 按 payment_id 核对 order_id、pay_dt、status、amount_cents。相同上报折叠后，取当日 success 的 amount_cents | P1、P2、P4 合计 4,000 + 6,000 + 5,000 = 15,000 分。排除 P3 失败及 P5 次日支付 |
| pay_users | 由上述流水的 order_id 查询全部 $.ods_order_info 的 user_id | A、A、D 映射为 U1、U1、U3，去重 2 人 |
| conversion_pct | 当日两组用户按 user_id 取交集，分母保留所有下单用户 | U1、U3 两人占 3 人的 66.67% |

## 关联与过滤风险

- 第 23–24 行 P2 只取一次。直接累计当日成功上报多计 6,000 分，得到 21,000 分。P1、P2 是同一订单的两笔合法支付，不能按订单或金额去重。若先筛状态或日期，有可能掩盖同号内容冲突。
- 第 15–16 行 A 有两条商品明细。两笔支付与两条明细通过订单号配对产生 4 行，A 金额翻倍，全站变为 20,000 + 5,000 = 25,000 分。第 29–32 行退款同样可能一笔支付对应多次退款。毛额不关联这两组明细。
- 下单与支付独立统计。若在下单左关联支付后筛选右侧成功状态，U2 会被过滤，下单人数变成 2，转化率误计为 100%。反之，仅以当日下单用户为起点会漏算只支付历史订单的人。
- 第 10、27 行提供跨日反例。将日期换成 1 月 16 日，只剩 B 的 P5 支付 2,000 分，支付 1 人、下单 0 人、转化率为空。仅用于解释边界，无新增交付日期。

## 角色适用知识

按 requirement-analyst、spark、虚构演练筛选。表中路径相对项目根目录，来源指知识登记依据。

| id 与版本 | 范围 | 文件 | 来源 |
| --- | --- | --- | --- |
| dimensional_modeling 1.0 | example:order_payment | knowledge/standards/dimensional_modeling.md | examples/order_payment/README.md |
| data_quality 1.1 | example:order_payment | knowledge/standards/data_quality.md | examples/order_payment/README.md |
| data_security 1.0 | project | knowledge/standards/data_security.md | docs/技术决策记录.md#008、009 |
| metadata 1.0 | example:order_payment | knowledge/metadata/order_payment.json | examples/order_payment/input.json |
| glossary 1.0 | example:order_payment | knowledge/glossary/order_payment.json | examples/order_payment/README.md |
| metrics 1.0 | example:order_payment | knowledge/metrics/order_payment.json | examples/order_payment/README.md |
| lineage 1.0 | example:order_payment | knowledge/lineage/order_payment.json | examples/order_payment/input.json |

本次仅用登记血缘核对源字段与过滤条件，无模型复用或企业口径结论。
