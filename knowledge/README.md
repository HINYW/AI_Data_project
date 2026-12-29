# 数仓知识库

[目录清单](catalog.toml)是资料入口。每个文件作为一个版本单元，登记 id、类别、状态、适用范围、版本、来源、角色与路径。目录中的 source 相对项目根目录，井号后是技术决策编号。path 相对 knowledge 目录。当前没有已批准的企业口径。

## 企业目录隔离

V1.2 第一阶段只建立[本机目录和隔离检查](../docs/V1.2企业知识库隔离指南.md)。公共 catalog.toml 禁止写入企业登记、审批引用或企业资料路径。现有 pending 仅为通用未决问题。独立本地登记及导入审核属于第二阶段，第一阶段不接收企业资料，不自动发现或启用词根及规则。

## 先选择场景

| 状态和范围 | 当前内容 | 使用限制 |
| --- | --- | --- |
| active / project | 分层、字段命名、数据安全三份项目约定 | 仅约束本工程，不能替代企业标准 |
| example / example:order_payment | 虚构订单与支付资料、演示规范、方言清单 | 仅在明确演练时使用 |
| pending / enterprise | [未决问题](business/pending.md) | 供收集证据，不能用于放行 |
| template / template | [条目模板](templates/entry.md) | 供起草，不能作为事实 |
| active / enterprise | 暂无 | 需单独批准，并按业务域、角色和引擎筛选 |

在项目根目录运行下列命令。Windows 将 python3 替换为 py -3。工具只读，输出匹配文件、版本和来源，不连接数据库。

```bash
python3 scripts/check_knowledge.py
python3 scripts/check_knowledge.py --role model-designer --domain trade
python3 scripts/check_knowledge.py --demo --role model-developer --dialect hive
python3 scripts/check_knowledge.py --demo --metric pay_cents
```

默认只选项目约定。--domain 与 --demo 互斥。当前无企业私有加载器，公共入口不接受生效企业登记。缺少适用的企业规则时报告待确认，退出码 0 只说明目录检查完成。未知引用或目录损坏返回 1。使用 --demo 额外核对模拟表、字段、关联、词根和血缘。角色过滤用于按需阅读，不提供文件访问权限隔离。

## 十五类资料

| 类别 | 入口 | 使用方式 |
| --- | --- | --- |
| 1 分层 | [分层边界](standards/warehouse_layers.md) | 选用必要层次，复核依赖 |
| 2 维度建模 | [粒度和关联](standards/dimensional_modeling.md) | 区分支付、订单与明细 |
| 3 表命名 | [命名示例](standards/table_naming.md) | 复核业务主题和周期 |
| 4 字段命名 | [项目约定](standards/column_naming.md) | 核对英文拼写、词根和单位 |
| 5 标准词根 | [演练词根表](word_roots/order_payment.json) | 拆解样例模型标识符 |
| 6 数据类型 | [类型与精度](standards/data_types.md) | 核对金额、日期和比例 |
| 7 SQL 开发 | [脚本约定](standards/sql_development.md) · [Spark](dialects/spark.md) · [Hive](dialects/hive.md) | 按引擎选一份方言清单 |
| 8 SQL 性能 | [执行计划复核](standards/sql_performance.md) | 确认扫描、倾斜和关联风险 |
| 9 数据质量 | [断言设计](standards/data_quality.md) | 对照数据断言及实测证据 |
| 10 数据安全 | [权限与材料](standards/data_security.md) | 明确脱敏、交付和执行边界 |
| 11 业务指标 | [口径字典](metrics/order_payment.json) | 追查人数、金额与转化率的定义 |
| 12 表元数据 | [五张源表](metadata/order_payment.json) | 复核字段、键和重复策略 |
| 13 业务术语 | [术语表](glossary/order_payment.json) | 解释同日转化和支付冲突 |
| 14 公共模型与维度 | [候选模型](models/order_payment.json) | 判断粒度和复用限制 |
| 15 血缘 | [字段依赖](lineage/order_payment.json) | 从应用指标逐级回溯到源字段 |

## 演练与维护

以 [订单样例](../examples/order_payment/README.md) 为准。血缘以目标列为键，值为影响该字段的直接依赖，包含过滤和分组条件。同表引用表示计算依赖，不要求在同一 SELECT 中复用别名。样例转换规则见指标字典及模型复用条件。实际企业模型是否存在仍需核实。

例如，支付人数可以包括支付历史订单的用户，同日转化率的分子只算当天既下单又支付的用户。把样例日期换到 1 月 16 日，B 的支付为 20 元，当天下单人数为零，转化率应为空。

当前公共 catalog 严禁企业正文、审批引用及生效登记，只有既有 pending 占位。下述为未来独立加载器的规划。后续获准录入企业知识时，先确认资料可存放于该项目。只接收获准的脱敏内容。使用模板建独立文件，初始登记为 pending。经人工确认后，单独维护 knowledge/enterprise 下的内容文件及来源证明，登记 scope 为 enterprise，填写 domain、approval_ref、适用角色，方言专属资料还要填写 dialect。更新版本并保留旧依据和影响清单，不直接把示例改为已生效。程序只检查登记信息，批准真伪、有效期与业务适用性由人工核对。

每次角色交接附上实际采用的条目 id、版本、范围和证据。不同来源冲突时列出影响，联系主会话确认。规则变化须评估受影响的设计、脚本、质检与验证结果，不能直接复用旧结论。

## 个人范围 · 第二阶段已批准，具体条目另审

[管理指南](../docs/V1.2个人知识管理指南.md)涵盖本机隔离、录入和逐版本审批。[标准与广告分类草案](../docs/V1.2个人标准与广告分类草案.md)和 templates 下的个人知识模板仅供评审及演练，均不属于生效知识。公共目录保持原 19 条。个人查询须显式指定 --personal、--domain 和 --role，返回匹配摘要，不混入企业、示例或项目内容。正式默认 Hive，订单示例默认 Spark。

[第三阶段广告词根与命名手册](../docs/V1.2广告词根与命名手册.md)说明如何绑定含标准名、同义词、来源字段和精确例外的字典。[广告模板](templates/ad_roots.toml)仅供离线演示，不会自动登记或生效。
