+++
id = "fact_grain"
version = 1
topic = "fact_grain"
category = "维度建模"
source_kind = "public"
source = "Kimball Group, Dimensional Modeling Techniques"
section = "Grain / Facts for Measurement"
domain = "ads"
roles = ["requirement-analyst", "model-designer", "quality-reviewer"]
dialect = "hive"
expires = "2027-12-31"
exceptions = "多值归因和历史维度需另审。"
examples = "按虚构曝光事件声明一行的含义。反例是只写按天分区而没有说明一行代表什么。"
checks = "核对事件键唯一性，关联前后核对行数和金额。"
impact = "需求分析、事实表设计、质量复核。"
+++
个人标准候选，待审。先用一句话声明每行代表的业务事件，再列出维度键、度量、时间语义和重复处理。分区列单独记录。不同粒度的事实先核对聚合层级再组合。
