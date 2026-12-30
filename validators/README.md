# SQL 静态检查与离线安全

按[环境搭建指南](../docs/环境搭建指南.md)安装锁定依赖。命令只读取文件，不连接数据库。工作流在提交及批准前自动检查。手工预检不创建或批准需求。

## 先试三条命令

在项目根目录执行。Windows PowerShell 将 `.venv/bin/python` 换为 `.\.venv\Scripts\python.exe`。这些文件只演示语法和列映射，不能用于核算支付金额。

```bash
.venv/bin/python -m validators examples/sql_checks/schema.sql --stage model_design --demo
.venv/bin/python -m validators examples/sql_checks/payment.sql --stage model_development --schema examples/sql_checks/schema.sql --partition 2026-01-15 --demo --dialect hive
.venv/bin/python -m validators examples/sql_checks/checks.sql --schema examples/sql_checks/schema.sql --demo
```

预期三次均为 `blocked=false`、`executed=false`。把第二条的日期换成 2026-01-16 可复现 SEC001。退出码 0 表示没有静态阻断，1 表示存在阻断，2 表示预检未完成。正式预检默认 Hive 3.1.2 和只读验证阶段，--demo 仍默认 Spark，显式 --dialect 优先。正式预检去掉 --demo，改用 --domain 指定已登记业务域。预检只比较本次传入的脚本与设计，多个 ETL 文件共同覆盖设计时以工作流整批检查为准。

## V1.2 第四阶段 · 配套附件

完整命令和反例见[Hive SQL 开发与检查指南](../docs/V1.2HiveSQL开发与检查指南.md)。设计预检加 `--dictionary`，校验预检给 checks.sql 加 `--assertions` 并指定对应日期和方言。配套检查拒绝字典的表列、分区、类型及精度差异，拒绝查询输出、断言键、编号与引擎等不一致。单文件预检缺附件显示 `pairing=not_provided`。送审不可缺附件。开发的 init.sql 保持只读，同批同目标禁止混用覆盖和其他写入。目标冲突比较忽略大小写，同名目标任一侧缺库名时按可能重合处理，不扩大已审目标授权。只接受单段表名或库表两段目标。

保留原编号和等级。新增问题明细用 check 区分 dictionary、assertions、write_scope 和 validation_scope。验证计划仅绑定根目录 checks.sql，多条检查放在同一文件，新增 SQL 文件会阻断配对。断言小数和容差从原始 JSON 文本按十进制精确解析。position 指向附件对应的逻辑位置，若有 sql_file，statement 和 line 对应此脚本。impact、suggestion 提供风险和修订方向。通过配对只证明受支持的结构相符。

## 如何阅读检查结果

[规则清单](../config/quality_rules.toml)登记 14 项。以下 9 项有静态检查，语法解析基于 SQLGlot，不能证明引擎一定接受或执行成功。

| 编号 | 检查范围 | 默认处置 |
| --- | --- | --- |
| SQL001 | 方言解析、无查询列、空脚本、多余逗号等 | 阻断 |
| SQL002 | SELECT *、别名.*，排除 COUNT(*) | 提醒列出字段 |
| SQL003 | 本次设计声明的分区表，检查本层 WHERE 中分区列与字面值的直接比较、IN 列表或 BETWEEN 范围 | 高风险，核实读取范围 |
| SQL004 | CROSS JOIN、带 OR 或缺少明确跨表列比较的关联，支持 USING | 高风险，复核基数与放大 |
| NAM001、NAM002 | 目标表分层前缀、表与字段拼写、重复列、部分保留字和有效词根 | 阻断 |
| MOD001 | 物理来源层、反向依赖、自引用、批内循环。按作用域区分 CTE | 阻断 |
| DEV001 | 显式 DDL、写入目标、分区、输出列名和顺序、ETL 覆盖 | 阻断 |
| SEC001 | 未允许的语句、外部路径、部分反射和脚本调用、无范围覆盖及日期错位 | 阻断 |

`issues` 中含规则、严重度、文件、语句序号、可得行号、证据与建议返工阶段。序号 0 表示文件或整批检查，行号为空时依据语句定位。`partition_metadata_missing` 列出未从设计获知分区的来源。高风险和提醒须交独立质检，保留在归档中。函数包裹的关联键、动态分区过滤等复杂表达式可能触发保守提示。实际基数、数据类型转换、分区裁剪及日期口径均需复核。

`manual` 中 MOD002 粒度、MOD003 模型复用交独立复核。`execution_required` 中 DQ001 唯一性、DQ002 非空、DQ003 金额对账需要真实或对应演练的执行证据。当前不会自动生成这些断言，也不会据空的问题清单推定通过。

## 交付约束

- 分析原始材料留在 00_input。阶段目录仅接收非空 UTF-8 Markdown、JSON、SQL，无链接、无文件名大小写冲突。嵌套目录及大写 SQL 扩展同样检查。分析交付只收文档与 JSON。报告内容及嵌入文档的代码片段仍需人工审阅。
- 设计的 schema.sql 使用显式 CREATE TABLE，支持 ORC、Parquet 和单个日期分区。Hive 样例采用 STORED AS，Spark 可使用 USING。默认企业路径要求有效的企业词根，企业私有加载器尚未建设。无依据时继续阻断，不回退个人或演示词根。订单演练保持原有 JSON 词根。
- 开发允许查询和对设计目标 INSERT … SELECT。使用静态分区写入时，日期字面值必须等于建档日期，禁止全表覆盖。每个分支按设计顺序逐列输出，表达式显式起别名。init.sql 之外的 ETL 应覆盖所有目标。重复执行策略、历史回补及调度占位符由人工核实。
- 上游矩阵为离线保守默认值，企业例外需另行确认。仅演练允许 dws_trade_user_di 按[示例血缘](../knowledge/lineage/order_payment.json)直接引用 ods_order_info。源表原名、源字段、外部模型及跨库同义名称需要人工核对。
- 质检和验证脚本只接受查询。数据验证仍分计划和结果两次提交。检查不会执行 SQL、调用数据库客户端或提供写库开关。
- `submit` 被 SQL 规则阻断时，记录 checks_rejected 及文件摘要，状态不推进。先刷新 revision，再修正草稿。批准时重算并比对，规则及检查程序的变化从模型设计起复核。历史版本和证据不进入 Git。

## 可选的 Codex 提前拦截

Git 工作副本使用 .codex/hooks.json 的 PreToolUse 和 validators/hook.py。按[官方说明](https://learn.chatgpt.com/docs/hooks.md)在可信项目中检查配置与脚本，使用 /hooks 审阅后才可启用。更新定义后重新核实信任状态。macOS 需 python3，Windows PowerShell 需 py -3。无 Git 的 ZIP 副本直接使用工作流。

该辅助检查对常见 Bash 直接调用（如 hive、beeline、spark-sql、spark-submit）返回拒绝，不记录命令。别名、包装程序、MCP、Python 驱动及外部终端不在可靠覆盖范围内。Hook 未启用、命令超时或解析器漏报均不能视为已授权。项目本身不持有凭据，不提供 SQL 执行接口。实际数据库权限须在外部隔离。

## 个人词根预检

个人设计、开发显式使用 --personal --domain，按[命名手册](../docs/V1.2广告词根与命名手册.md)列出 --require-topic 和可选 --names。开发预检同时提供 --schema，脚本文件按实际目标表命名。NAM001 和 NAM002 继续阻断，缺依据、字典不一致或附件无效时拒绝完成检查。预检不写需求审批，个人库加载可能按登记协议完成中断批次。不要在真实库上做恢复试验。

个人来源映射会检查带括号的直接列引用及带括号的物理表，集合查询的每个输出分支都要符合设计。已登记的直接来源不匹配或多源缺限定时触发 NAM002。分支无法确认、输出别名或列序错误时触发 DEV001。参见[示例及限制](../docs/V1.2广告词根与命名手册.md)和[回归测试](../tests/test_word_roots.py)。
