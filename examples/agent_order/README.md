# 五角色协作样例 · 虚构订单

本目录保存 DEMO-AGENT-001 的示例副本。五个 Agent 依次交付，模型开发与质检由不同角色承担。主会话复核时修正了 Q07 的目标重复行处理。三层数仓脚本采用 Spark SQL，统计北京时间 2026-01-15 的全站指标。

| 阶段 | 阅读入口 | 原需求进度 |
| --- | --- | --- |
| 需求分析 | [口径](01_analysis/requirements.md)、[指标](01_analysis/metrics.json) | v1 已批准 |
| 模型设计 | [粒度和复用](02_design/design.md)、[建表定义](02_design/schema.sql) | v1 已批准 |
| 模型开发 | [三层脚本](03_development/implementation.md)、[调度与恢复](03_development/schedule.md) | v1 已批准 |
| 独立质检 | [14 项规则复核](04_review/review.md)、[两项提醒](04_review/issues.json) | v1 已批准，提醒未关闭 |
| 数据验证 | [验证方案](05_validation/validation.md)、[校验 SQL](05_validation/checks.sql)、[断言](05_validation/assertions.json) | 方案已确认，等待 Spark 实测与最终审核 |

## 在新电脑复算

按[交接说明](../../docs/项目交接说明.md)准备项目环境。在项目根目录用虚拟环境的 Python 运行 `python -m scripts.run_agent_demo`。运行时不调用 Agent，不连接数据库，不读写审批。可选 `--export transfer/agent-v1.1` 导出到新目录，已有目录会被保护。

1. [原始输入](../order_payment/input.json)中 P2 重复出现。按流水号核对全部字段并折叠完全一致的上报后，当日 P1、P2、P4 共 15000 分。
2. [复算脚本](../../scripts/run_agent_demo.py)使用 Python 构造三层数据，另从原始流水和订单计算对账依据。确认 9 条校验查询输出列与 40 项断言逐一对应后，比较数值和类型。SQL 仅用于静态检查。
3. 查阅[离线报告](baseline/report.md)和[明细](baseline/simulation.json)。重点检查 Q05、Q07 和 12 个补充场景。两笔金额向相反方向各改一元时，总额不变，事件内容比对能发现 4 个差异组合。

原始材料中的 00_input 对应这里的 examples/order_payment。保留各阶段交付时的标题、版本及源文件引用，目录链接已调整。文中的待审核字样反映交付时点。以原机受控工作流为准，不能根据示例恢复或代签审批。此处不包含运行历史、审批文件、执行结果或凭据。
