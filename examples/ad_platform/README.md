# 投放效果与消耗日报 · 离线设计样例 v1

**全部虚构、待审、不可生效。** 本目录没有正式需求、审批或实测结果。只在受信任项目副本运行 `python -B -m scripts.ad_replay`，无外部输入、网络、导出或落库。示例截止时间和金额仅用于下列测试。

从[七份输入契约](sources.json)和[逐笔样本](input.json)进入[总线矩阵与复用评估](reuse.md)，再查[目标字典](dictionary.json)、[字段血缘](lineage.json)、[指标字典](metrics.json)、[断言与回补](validation.md)及[固定手算预期](expected.json)。字段规则和名称仅用于设计，不能直接送审为工作流附件。

## 5.1 过程与知识索引

下表各行 ID 即主题索引，共享元数据为 v1、ads、fictional、Hive 3.1.2、分析与设计、质检与验证、无正式有效期。按[分类草案](../../docs/V1.2个人标准与广告分类草案.md)中同编号及[开发方案](../../docs/开发方案.md)第 20 节定位内部来源。S04/S11 查术语与过程，S01–03/S05 查复用与字段，S06–10 查精度、质量、隐私和恢复。此处只作索引，不向知识登记工具提供授权。个人来源、适用期、版本及例外须另核。有效项目约定走原公共检索，订单示例、个人与企业规则不互相替代。

| ID | 输入与业务含义 | 输出与易混项 | 例外、检查与未决影响 |
| --- | --- | --- | --- |
| A01 | 广告主为投放主体，账户为投放或资金管理边界 | 样例按账户分隔同名键 | 缺代理、账户历史和本位币，不合并主体或跨币统计 |
| A02 | 计划控制投放，创意表示展示内容，素材可被复用 | 计划状态和创意版本分别匹配，事件显式携带计划与创意 | 同一创意出现于两计划时不扩行。缺关系历史不能证明授权投放，缺共享预算版本不计使用率 |
| A03 | 一个请求可提供多个机会，广告位承载机会 | 机会可被填充，返回不保证实际展示 | 一请求两机会只填一个。缺机会与合格条件停算填充率 |
| A04 | 出价响应参与竞价，获胜通知描述竞价结果 | 成交和实际曝光分开 | 竞胜未展示，不凭成交价确认扣费 |
| A05 | 返回、渲染、曝光通知、可见判定、点击为不同事件 | 按独立键分别数曝光与点击，版本化有效性另计 | 两次点击可指向同一曝光。缺可见性测量不报可见曝光，未知质量单列，不作有效 |
| A06 | 转化是行动，回传是送达，触点是候选影响事件 | 按修订选转化，按规则版本分配贡献 | 多触点合计只分配一次。缺触点保留未归因，未知窗口或身份依据不跨端推断 |
| A07 | 扣费为记账动作，退款退还款项，冲正纠正原记账 | 毛扣费与净变动并列。预占、释放只影响可用余额 | 部分退款和冲正各有流水。检查原单、方向、单位和上限。缺税费、赠款、关账规则不定正式消耗 |
| A08 | 广告主应收、平台收入、媒体应付与实结各依独立凭据 | 按主体、账期、币种及单据拆差 | 缺合同与账单不得将净扣费认作收入或结算 |
| A09 | 流量裁定有版本和时点，采集完整性另查 | 过滤与追款独立记录 | 后判无效需定位原日和调整流水，不能凭失效标记删账 |
| H01 | 标识加工依赖目的、授权时段和撤回依据 | 只用虚构事件键，无用户或设备对应表 | 撤回后暂停依赖加工，复核缓存、派生结果与保留范围 |
| H02 | 分组依赖随机化单位、版本和观察期 | 归因贡献不代表因果增量 | 仅实验组筛已曝光会改变分母。缺对照、污染与样本比例核对不推增量 |

## 方法出处与适用范围

2026-12-30 查阅 Kimball Group 在线技术条目（网页无固定版号）及 IAB Tech Lab OpenRTB 2.6 的公开正文。仅核对下列方法，未从外部引入数据、阈值或平台规则。

- [Grain](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/grain/) 与 [Bus Matrix](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/enterprise-data-warehouse-bus-matrix/) 支持先定行粒度、按过程对齐维度。
- [Additive, Semi-Additive and Non-Additive Facts](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/additive-semi-additive-non-additive-fact/) 支持保留分量再算比率。[Type 2](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-2/) 说明版本行及有效期。本例只模拟区间匹配，无物理代理键实现。
- [OpenRTB 2.6 §3.2.1、§3.2.4](https://github.com/InteractiveAdvertisingBureau/openrtb2.x/blob/main/2.6.md#objectbidrequest) 的 BidRequest.imp 至少包含一个 Imp，仅作机会基数参考。
