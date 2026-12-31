# 数仓需求工作流

主会话负责汇总和记录用户决定。引擎负责一个需求的本地文件、交接顺序、审批及版本检查。全程离线，不调用模型、不连接数据库。模型执行、人工确认和数据库权限仍各自独立。

## 先试一次暂停与恢复

在项目根目录运行，macOS 使用下方命令，Windows PowerShell 将 .venv/bin/python 换为 .\.venv\Scripts\python.exe。DEMO-005 是新建的隔离演练编号。若已存在，改用新编号。不要覆盖旧版脚本生成的 DEMO-001。

```bash
.venv/bin/python -m workflow.cli create DEMO-005 --demo --title "订单演练" --source examples/order_payment/README.md --partition 2026-01-15
.venv/bin/python -m workflow.cli start DEMO-005 --actor analyst
.venv/bin/python -m workflow.cli pause DEMO-005 --note "等待口径确认"
.venv/bin/python -m workflow.cli resume DEMO-005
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

下面是各自独立的命令示例。批准与驳回二选一，示例文字不构成任何授权。--revision 是可选的并发保护，使用 status 返回的当前值。建议主会话每次写操作都携带该参数。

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
