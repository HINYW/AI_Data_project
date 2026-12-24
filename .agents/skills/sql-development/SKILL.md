---
name: sql-development
description: 根据已审核模型和 DDL 编写离线 Spark SQL 或 Hive ETL、初始化脚本与调度说明。用于模型开发，不审批或执行 SQL。
---

# 实现已批准的模型

核对 01_analysis 和 02_design 的有效版本、schema.sql、字段映射、词根和目标引擎。按 config/project.toml 与 config/dialects 下相应配置选一种方言，未定版本需要注明兼容性风险。正式词根缺失、设计与口径冲突时返回主会话。虚构样例只在明确演练时采用示例规则。

- 按目标列顺序显式映射，检查空值、类型精度及分区字段。金额以确定精度计算，除法先处理分母为零。每个关联给出两侧期望基数和去重依据。同键不同内容不可无依据任选一行。
- 先划定写入分区和读取时间窗口。支付日与订单日可能不同，不能仅因为同日调度而裁掉历史订单。说明迟到数据与补数策略，避免重复追加。标注调度变量的格式和替换方，禁止把占位符当成已解析值。
- 将初始化与日常分层脚本分开。不得自行调整批准的 DDL。逐项比对设计并列出尚未执行的检查，保留独立质检环节。

按 templates/development/implementation.md 输出 03_development/implementation.md、init.sql、每张目标表独立的 ETL SQL 和 schedule.md。标明输入版本、依赖顺序、影响分区、重跑方式及风险。不要连接引擎。
