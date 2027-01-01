# 数仓需求工作流

主会话负责汇总和记录用户决定。引擎负责一个需求的本地文件、交接顺序、审批及版本检查。全程离线，不调用模型、不连接数据库。模型执行、人工确认和数据库权限仍各自独立。

## 受控需求交接与恢复

1. 经授权在原机停写，确认无运行中的提交或审批，再按整份需求备份原始输入、全部 run、历史事件、`history/blobs`、状态及已有回执。单独受控保留同批版本和完整性清单，禁止把备份混入项目交付。
2. 在空的受控目标恢复同版程序及完整需求，先比对实际文件、事件序列和每个快照摘要。用 `python -B -m workflow.cli history 编号` 做只读核对，只向外提供获准的摘要。不得把完整输出写进共享日志。只读阶段不用 `status`，它可能修复缓存或记录失效。
3. 逐一比对原引擎、修订号、每阶段版本与审批绑定、当轮目录、引用和待结果计划。缺文件、历史不连续或证据错配时停止，在另一空副本从核实过的备份复原。不删除锁，不修改已审原件，不从缓存或示例反建审批。
4. 仅在恢复核实且用户明确授权继续后，主会话查询 `status 编号 --full`，用最新修订和当轮目录交接。规则变动先处理失效，已批版本变更须明确返工。若修订不符，重新核对历史，禁止盲目重复决定。
5. `WAITING_RESULT` 只表示等待同版实测。依次核脚本、批次、截止、证据范围与断言，不得把演练值填入现有需求。离线候选的[两项等待记录](../docs/V1.2离线验收.md)均不具备业务放行依据。

## V1.2 第七阶段 · 虚构广告日报

仅在获准新建时用 `python -B -m workflow.cli create-ad-demo DEMO-ADS-新编号`，将“新编号”替换为未使用的大写字母或数字。已有演练按原编号接续。此命令固定生成 brief.md，使用 Hive、D 为 2026-01-01，保留演练标记和空正式业务域。不能传入自选源、订单词根、个人依赖或正式业务域。旧订单仍用原命令。

主会话先查 `status 编号 --full`。按最新修订号和 requirement_analysis 阶段，以 requirement-analyst 启动。再查 status 和 references，将本轮目录、原始输入、项目安全约定及三份固定广告材料交给分析角色。虚构来源的引用码绑定本轮、角色、路径和文件摘要。没有固定答案、私有知识或已审业务规则。文件缺失或摘要不符时停止，恢复核验过的版本。

只接收分析模板和四个附件。主会话核对实际使用依据后，以当前阶段、修订号及逐条 `--cite` 送审。关键问题待用户确认时停止在分析阶段。需要更改已交付内容时先按下文返工。

### 广告模型设计

用户明确批准对应分析版本、授权设计后，由主会话核对当前修订及分析快照，按 model_design 和 model-designer 启动。只传递已审分析、固定输入和本轮 references。设计须核对并引用固定的 sources.json、reuse.md、dictionary.json 和 lineage.json，另按实际使用记录项目约定。不要传递分析阶段的引用码、手算预期或个人知识。

本轮只接收 design.md、schema.sql、dictionary.json、lineage.json 和 reuse.md。设计 v2 起，[广告演练检查](ad_design.py)在共用静态检查上核对九个 ORC 目标、业务键、粒度、日期角色、列序、类型、可空性及来源集合。点击、转化、归因必须在 dt 前保留非空 arrived，两级效果汇总各四个分量可空。以固定材料约束命名，仅在内存中向共用静态检查器提供本例可用词根，不从提交内容登记新词根。设计输出及样例均不能批准正式命名规则。

两份 JSON 的 version 须为本轮设计版本整数。字典 grain 和关键转换采用本演练约定的固定表述，见 GRAINS、FIELD_RULES 和 BRIDGE_RULE。仅改写这些受控表述也会触发拦截，补充解释写入设计正文。血缘的 contract 按本轮需求、分析 run、设计 run 核实，限定三个 UTC 截止、可比较日期、单表单日单元键、归因窗口、证据字段、四类结果键及资金零容差。返工后重新生成本轮声明和引用，不能直接沿用旧版。原版历史仅供追溯。

contract 仅用于本次演练设计。示例清单、状态与回传格式写在设计正文，不能作为第六份附件、实测结果或授权。四类结果分别为效果、行动、预算和账户币种资金。资金独立汇总，不新增物理表。运行空间、逐单元授权、发布、跨截止结果绑定和授权回补留待后续实现。仍按原工作流限制单日分区及同批覆盖。

送审及审批均复核上游、附件和静态规则。送审事件落盘前及审批时核实本轮输入、规则与交付的快照原件。审批和驳回仅接受对应整数版本。分析变更从分析起失效，设计规则或冻结交付变更从设计起失效。status 可能仍显示快照损坏前的历史决定，不能用作快照完整性证明。发现损坏的快照或固定材料时先停止，按原摘要恢复。设计仍需人工复核业务语义、粒度、复用、空值和回补。

### 广告模型开发

获得用户对具体设计版本的批准和开发授权后，按最新修订以 model_development、model-developer 启动。先核对两阶段审批、原始快照和设计复算报告，再向角色提供当前目录和本轮 references。开发角色核实并引用固定虚构来源 sources.json、dictionary.json、lineage.json、input.json 和实际使用的项目约定。不得传递固定答案、个人知识、旧轮引用码或正式凭据。开发未获批准前不能启动质检。

开发目录只接收以下 18 份文件，均为离线草稿。

- 九张已审目标各一份同名 SQL 模板，每份仅有一条单日静态分区覆盖语句。建表定义沿用已审 schema.sql，init.sql 只读预检七源。
- diagnostics.sql 只读检查重发、冲突、历史解释、整组归因、资金链和覆盖范围。performance.sql、conversion.sql、budget.sql、billing.sql 独立查询四类结果。依赖的 dwd_ad_evidence_scope 是同版回执与异常状态的只读投影，DWS 另用表名核内部证据。缺接口或缺回执时不能假定完整。
- implementation.md 记录上游版本、DDL 摘要、来源和交付边界。schedule.md 记录参数、依赖、证据字段、空值与重跑。manifest.json 是主会话用 [plan](ad_development.py) 从当前工作流状态及本轮 SQL 原始字节生成的静态预览。使用 workflow.state.encode 序列化。脚本或版本变化须重建，预览标识不可用于执行。

预检按三个 UTC 截止分别展开 1、2、3 个业务日。每批次调用共用静态检查，将日期固定为该单元的已审日期，禁止动态分区、附加语句写入、错表和重复覆盖。按来源逐个核对排他截止、历史边界、证据运行和日期，并核对 SQL 列作用域和输出顺序。直接半连接等未能逐一识别物理来源时阻断。需要先在独立子查询中按要求筛选。静态检查不验证 Hive 实际执行计划、内容正确性、来源到齐、权限或结果，保留人工复核与实测要求。

### 广告独立质检

开发获批且取得质检授权后，使用 quality_review 与 quality-reviewer。主会话核实执行者未参与开发，交接已审三阶段原件及本轮 references。独立核对并引用 sources.json、metrics.json、dictionary.json、lineage.json、reuse.md 和实际使用的项目约定。禁用预期答案、开发引用码及私有资料。

只交付 review.md 和 issues.json。除通用的 severity、status、evidence 外，每项填写 rule、location、impact、target、retest。target 指向最早需要返工的分析、设计或开发阶段 ID。尚有 open 的 block 时通用检查拒绝送审且不会保存交付。主会话核实报告后可用 fail 注明原因并封存两份草稿，待用户决定返工。无阻断才可按本轮实际引用送审。

### 广告离线验证

质检批准并取得验证授权后，以 data_validation、data-validator 启动。按当前 run 核对四项上游审批、快照与实际引用。固定虚构材料仅 sources.json、input.json 和 metrics.json。不得向角色提供预期答案或私有资料。

首次提交仅含 validation.md、checks.sql 和 assertions.json。按本轮实际来源逐项给出引用码。查询只读七源九表。验证 v3 按 Hive 语法树核对每个物理读表节点的直接筛选条件。Q20 仅查 1 日 A/P/X 效果键，其他查询限定 1–3 日，所有 ODS 来源还须限定 arrived 严格小于 4 日零点。锚点分区为 2026-01-01，校验目标是最后排他截止 2026-01-04T00:00:00Z 的独立版本，前两截止只做 Python 参考计算。SQL 和断言摘要冻结，初稿另存快照。离线计划可交用户审阅，状态为 WAITING_RESULT。

只有明确授权执行并取得同版脱敏实测后，才能按下文通用流程回传。直接取最新 result_binding 的全部字段，广告演练另按下列范围逐项核对。结果不能复用其他截止或脚本的值。等待结果时保留原引用，不能重新传 --cite。未执行不得生成 results.json、批准验证或归档。

**验证 v3 的离线回传约定**

- `development_manifest_sha256` 对应已审开发预览文件。`manifest_sha256` 是 [plan_scope](ad_validation.py) 的 UTF-8 紧凑 JSON 摘要，键排序，保留非 ASCII 字符。范围含本轮 run_id、space_id、证据版本、来源与规则、分析设计及脚本版本和 39 项 unit_plan。标识仅在此轮有效，尚无实际空间或执行清单。
- 在完整绑定外只收 source、executed_at、actual、source_receipts、units、consumption。执行时间须带时区且不能早于截止。七源回执按输入 rows 下每个来源原始数组分别计算同格式摘要。actual 按全部断言精确比对。
- 每项继承 unit_plan 的 name、dt、reads、渲染脚本摘要，附 run_id、space_id、cutoff、manifest_sha256、evidence_version、source_sha256、engine_version 和 SUCCESS 状态。units 另含 row_count、partition_keys_sha256，按日对照排序后的逻辑主键数组。consumption 另含 rows，按结果粒度键及各指标的分量、状态、原因、窗口、完整性和来源比对。空分区及零行结果均须逐日提交，拒绝范围缺失、重复、额外字段或类型不符。
- 虚构样本的完整、错版和恢复回传只在临时副本测试。以上检查不能认证物理文件、来源声明或运行身份。真实结果还需独立核对引擎日志、完整分区内容及执行依据。

## 先试一次暂停与恢复

在项目根目录运行，macOS 使用下方命令，Windows PowerShell 将 .venv/bin/python 换为 .\.venv\Scripts\python.exe。DEMO-005 是新建的隔离演练编号。若已存在，改用新编号。不要覆盖旧版脚本生成的 DEMO-001。仅限获准的临时副本。下例假设从零开始且没有其他写者，每次写前用 `status DEMO-005 --full` 确认实际修订号，若与示例不同则先核对历史。

```bash
.venv/bin/python -m workflow.cli create DEMO-005 --demo --title "订单演练" --source examples/order_payment/README.md --partition 2026-01-15
.venv/bin/python -m workflow.cli start DEMO-005 --actor analyst --revision 1
.venv/bin/python -m workflow.cli pause DEMO-005 --note "等待口径确认" --revision 2
.venv/bin/python -m workflow.cli resume DEMO-005 --revision 3
.venv/bin/python -m workflow.cli status DEMO-005 --full
.venv/bin/python -m workflow.cli history DEMO-005
```

执行后回到原来的 RUNNING，未作任何审批。create 只复制指定单个普通文件。可在首次 start 前补充材料到 00_input。正式任务使用 REQ-001 等独立编号，去掉 --demo，附 --domain 及 --dialect spark 或 hive。默认企业路径仍要求适用的企业词根，不能用个人或示例补齐。显式个人路径按下文选择。

## 当前阶段如何交付

命令返回 revision（整个需求的修订号）、current_stage、version（当前阶段的版本）、run（本次运行标识）和 directory（相对需求目录）。未启动阶段的版本为零。使用 status --full 获取完整清单。脚本以非零退出码报告错误，遇到中断先查状态再重试。

1. start 创建版本专属子目录，例如 01_analysis/v0001-随机标识。主会话将 directory、输入路径和上游批准版本传给角色，只允许在本次目录交付。上游文件位置见 stages 中的 directory。旧版本可查，不能原地替换。
2. 按[流程声明](../config/workflow.toml)填写主报告和 companions 配套文件。请替换示例文字。空白模板、空文件和无效 JSON 不能提交。正式有效性仍需人工核实。开发阶段除 init.sql 和 schedule.md，至少交付一个额外 .sql 文件。
3. 执行 submit。普通阶段通过文件检查即进入 PENDING_APPROVAL。提交后不要直接修改已冻结的交付文件。向审核人说明需求、阶段、版本、影响和未解决事项。仅在收到真实明确决定后使用 approve 或 reject。
4. 审批通过只开放下一阶段，仍需 start。最终人工验收后进入 COMPLETED，执行 archive 核对五个批准记录和全部当前快照并封存。归档完成后只允许查询状态或历史。

| 阶段 ID | 主报告 | 配套文件 |
| --- | --- | --- |
| requirement_analysis | requirements.md | metrics.json、dependencies.json、mapping.md、questions.md |
| model_design | design.md | schema.sql、dictionary.json、lineage.json、reuse.md |
| model_development | implementation.md | init.sql、schedule.md、目标表脚本 |
| quality_review | review.md | issues.json |
| data_validation | validation.md | checks.sql、assertions.json，收到执行证据后另交 results.json |

下面是各自独立的命令示例。批准与驳回二选一，示例文字不构成任何授权。CLI 支持并发保护。示例省略的参数在主会话操作时须补齐，每次写操作均携带最新的 --revision、当前阶段和适用版本。

```bash
.venv/bin/python -m workflow.cli submit DEMO-005 --stage requirement_analysis
.venv/bin/python -m workflow.cli approve DEMO-005 --stage requirement_analysis --version 1 --actor "演练审核人" --note "演示口径已核对"
.venv/bin/python -m workflow.cli reject DEMO-005 --stage requirement_analysis --version 1 --actor "演练审核人" --note "补充跨日规则"
.venv/bin/python -m workflow.cli rework DEMO-005 --target model_design --actor "演练审核人" --note "重核粒度"
.venv/bin/python -m workflow.cli fail DEMO-005 --note "阶段执行异常，需检查输入"
.venv/bin/python -m workflow.cli archive DEMO-005
```

## 自动检查

先按[环境搭建指南](../docs/环境搭建指南.md)安装依赖。设计阶段起，submit 和 approve 均自动调用[静态检查](../validators/README.md)。正式设计缺少适用词根即阻断。使用 status --full 查看各阶段 checks、待人工复核项和缺失的分区元数据。SQL 阻断事件保存在 history，刷新 revision 后修正草稿。升级前已运行的设计及下游版本会因新增规则失效，先备份在办需求再查询。

## 独立质检与数据验证

质检的 --actor 必须与开发执行者不同。issues.json 使用数组，无发现时写 []。每项至少写 severity（block、high、warning）、status（open、resolved）及 evidence。按角色说明补充规则、位置、影响和复查依据。未解决的 block 禁止提交，其他未关闭问题随最终状态保留。

设计时按[第四阶段指南](../docs/V1.2HiveSQL开发与检查指南.md)提交 schema.sql 和 dictionary.json，完整列序须包含分区列。开发 init.sql 只接受查询。校验脚本的外层输出与断言逐一对应，表达式显式起别名。可选 query 使用 Q01、Q02 等语句序号。规则快照含 validators/contracts.py，验证阶段另含 workflow/approval.py。失败、驳回或失效后，当前状态撤下旧 result_binding，原始绑定仍在历史事件中。旧版状态读取时也按此规则展示。缓存 state.json 在恢复旧事件时可能仍含历史绑定。查看当前依据请使用 status --full 和阶段状态，仅 WAITING_RESULT 可接收本轮结果。不要直接从缓存或旧事件复制绑定。重新送审后须使用新 run 取得结果。

验证分两次提交。先准备 validation.md 计划、只读 checks.sql 和 assertions.json。正式校验仅接受根目录 checks.sql，可包含多条带明确输出的查询。等待回传期间增加其他 SQL 也会被阻断。首次提交不带 results.json，进入 WAITING_RESULT。此时可以更新报告和补充结果，改动校验脚本或断言会使该版本失效。下面以测试数据举例。

```json
{
  "pay_cents": {
    "purpose": "核对当日成功支付金额（分）",
    "basis": "经确认的虚构订单预期",
    "script": "checks.sql",
    "engine": "spark",
    "partition": "2026-01-15",
    "expected": 15000,
    "compare": "eq",
    "tolerance": 0
  }
}
```

只有取得对应版本的脱敏执行结果后，才将 status 中的 result_binding 全部字段复制到 results.json 顶层，并在同一对象内增加 source、executed_at（含时区的 ISO 时间）、engine_version 和 actual（断言编号到实测标量的映射）。禁止从预期文件捏造实测。小数及科学计数法按原始 JSON 十进制文本精确比较。容差只能是数值零。布尔、整数、小数和字符串分别核对，建议金额使用已确认的整数分。单次 result_rejected 仍保留本轮等待状态和绑定。数量、编号、脚本摘要或结果不符时保留拒绝事件，未通过前禁止放行。核对报告后再次 submit，等待最终人工确认。

## 返工、恢复与历史

| 情况 | 引擎行为 |
| --- | --- |
| reject | 保留意见和旧版，重新 start 得到新版本 |
| rework | 退回已启动的指定阶段，目标阶段及下游失效，不动更早的有效批准 |
| pause / resume | 暂停运行、待审或等待实测的任务，恢复到暂停前状态 |
| fail | 记录运行失败原因及部分交付快照，重新 start 开新版本 |
| 文件或规则变化 | status 和后续流转会重新比较文件摘要，持久化最早受影响阶段及下游的失效。修改后执行 start 重做 |
| 进程中断 | 重开后查询 status。若仍在 RUNNING，在返回的原目录继续编辑，不重复 start |
| 状态副本丢失 | 以最后一条原子提交的历史事件重建 state.json。同版本冲突、缺少中间事件或损坏的权威事件需核实备份，不自动猜测批准 |

每个需求以 requirements/编号/history 下的顺序 JSON 事件为恢复依据。blobs 下按文件摘要保存输入、所选规则和产物原文。history 命令只读，列出全部事件及当时状态。status 在发现变化或缓存损坏时会写回修复结果。归档后以历史快照为准，现有目录不具备防篡改能力。

本机写命令以操作系统文件锁串行化，进程退出自动释放。不要手动删除锁文件。编辑报告时避免并行提交。换电脑前停止写入，按批准的安全渠道单独迁移完整需求目录及对应项目版本。状态不在 Git 中，不适用于多机共享目录并发写入。

## 当前限制

执行者名称由操作者提供，不做身份认证。文件级检查不能判断报告语义、外部证据真伪或企业规则完整性。不得把本地审批当成写库授权。静态检查与可选 Hooks 见[安全检查指南](../validators/README.md)。演示与正式记录使用不同编号和标志。

## 第二阶段工作区 · 新需求方言与个人引用

新建正式需求未指定方言时按 config/project.toml 使用 Hive 3.1.2。--demo 默认 Spark，显式 --dialect 优先。旧需求保留已有方言。创建时可用 --personal --domain ads 显式选择[个人范围](../docs/V1.2个人知识管理指南.md)，不能同时使用 --demo。工作流保留项目约定，以角色和必要主题的范围摘要绑定生效版本，具体条目在本机查询。建议逐项使用 `--require-topic 角色:主题`。未审、已停用、过期或争议未决时，允许整理材料，阻断相关送审、批准或归档。争议产生和裁决都参与受影响主题的摘要计算，暂停期间或两次检查间完成的裁决仍触发复核。隐式建档排除无争议的过期项，旧需求保留原必要清单。依赖调整使用交互式 rebind 和最新修订，见个人范围指南。缺少适用知识需停下澄清，不能用个人条目代替企业词根。

## 第三阶段 · 绑定个人标准词根

创建个人需求时显式声明两个角色的同一词根主题，例如 `--personal --domain ads --require-topic model-designer:ad_naming --require-topic model-developer:ad_naming`。仅适用于已另行批准的本机知识。角色和方言必须匹配。设计可先整理，送审需有效字典。开发启动、送审和审批须与已审设计使用相同版本。解除个人主题依赖后仍不能免除命名检查。详细文件约定、示例和摘要追溯见[命名手册](../docs/V1.2广告词根与命名手册.md)。本次修改了静态规则源码，升级后未归档的旧需求运行 status 可能触发原有规则失效流程，查历史先用 history，勿自动改写旧需求。

### 个人需求并发与恢复

- submit、approve、archive 先取得当前需求锁，再取得个人登记锁。从读取登记历史到写完工作流事件及缓存期间保留两把锁。知识更新使用同一登记锁，发生竞争时立即报错，不自动重试或越过校验。不同个人需求之间也可能暂时互斥。
- 停用、争议或替代先完成时，工作流重新检查主题摘要，从最早受影响阶段失效。若归档先完成，此后的知识变动不改写已归档历史。送审、批准和归档按事件的 updated_at 核对 UTC 日期，归档时间 archive.at 使用该同一时刻。该时刻与开始核对的日期不同则拒绝写入，刷新后按新日期复核。这里记录的是逻辑提交时间，不是磁盘写入结束的时间。
- 遇到锁冲突先等另一个操作结束。若写入异常，先查 history 确认最后的事件，再按 status --full 和最新 revision 继续。已落盘的事件可以重建缓存。不要直接删除锁文件、清空历史或原样重放审批。重绑交互不占用登记锁等待输入，后续送审重新确认依赖。
- 适用于同一台机器上遵循登记协议的进程。禁止直接改写历史文件，不把本地文件锁当作跨机器协调机制。

## V1.2 第六阶段 · 本轮引用清单

只在主会话已经获准处理的需求中操作。先核实 `status --full`，从中取当前需求编号、阶段、修订和实际目录。以下用示意编号，不能直接当作授权或审批。纯历史检查仍用 history。

```text
python -m workflow.cli references REQ-EXAMPLE --stage requirement_analysis --revision 2
python -m workflow.cli submit REQ-EXAMPLE --stage requirement_analysis --revision 2 --cite 本轮实际使用的引用码
```

- `references` 只查当前运行或等待结果阶段。阶段与修订必须匹配。它不写业务事件，读取时仍可能恢复缓存或中断的个人登记。出现 `refresh_status` 时按 earliest 定位首次变化，先执行 status 走原失效流程。遇到 `clarify` 先澄清必要主题或正式词根，阻断时不返回清单。`check_sources` 只表示可以逐项核对。没有登记过的业务条件仍需人工追问。
- `options` 是候选，主会话只把任务必需的部分交给角色。公共引用带 ID、版本、范围和依据。个人明细只在[个人库](../docs/V1.2个人知识管理指南.md)核实，引用码由需求、阶段、run、角色、域、引擎和具体版本摘要共同派生。在可信本机可用 `references` 加 `--match 已核对的个人版本摘要` 核实对应码，禁止回传私人原文和原摘要。受控参数也应避免进入共享终端历史。
- `submit` 按实际使用重复给出 `--cite`，当前 run 的 citations 只保存核对通过的声明。代码不推断人或模型实际读过哪些资料。为兼容旧流程，该参数可省略，未声明不视作已引用。省略不能免除必要主题、词根、静态检查、独立复核和人工审核。引用码无授权效力，不能跨需求、角色或 run 复用。验证计划进入 WAITING_RESULT 后清单固定，提交回传结果时不再传引用码。
- 失败、驳回和失效时从当前条目清除引用，历史事件保留。发生单次结果拒收仍沿用有效计划。原有配置、规则和必要主题摘要继续决定失效范围，引用清单不能缩小失效范围。技能文字调整不自动重写已有业务快照，设计或口径变化须回到最早受影响阶段。详见[角色交接表](../docs/第三阶段角色与技能.md)。
