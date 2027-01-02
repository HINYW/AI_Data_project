# AI-DW · 个人商业化广告智能数仓研发系统

**AI-DW 1.2.0 离线研发版。** 源码与发布说明已通过最终审核。请在本仓库的 GitHub Releases 中核对正式版本与附注标签 `v1.2.0`。 V1.2 八阶段离线系统建设已通过最终验收，成果归档于 `ea570b9`。当前副本在此基础上更新版本号与使用文档。先读[离线使用手册](docs/V1.2使用手册.md)，再查[复验与发布审批](docs/开发进度.md)、[第八阶段验收报告](docs/V1.2离线验收.md)和[发布方案](docs/开发方案.md#23-v12-正式发布方案)。

**适用范围。** 用虚构样例演练五阶段交付，检查 SQL、复算订单与广告指标。Windows 原生目录符号链接和 macOS 同版实机仍待补验。源码不附安装环境、依赖包或受控资料。

DEMO-ADS-001 已批准分析 v2、设计 v2、开发 v3 和独立质检 v2。验证 v3 停在修订 34、`WAITING_RESULT`，79 项断言待实测。项目副本不含需求历史，缺历史时不要从示例补建。

已交付[广告词根与命名检查](docs/V1.2广告词根与命名手册.md)、[Hive SQL 自动检查](docs/V1.2HiveSQL开发与检查指南.md)、[商业化广告样例](examples/ad_platform/README.md)及[角色知识适配](docs/第三阶段角色与技能.md)。系统验收不授予具体知识生效或集群执行权限。

第五阶段可在项目虚拟环境运行 `python -B -m scripts.ad_replay`，将虚构事件、触点与账务明细复算后核对 19 项固定预期。[对账说明](examples/ad_platform/validation.md)列明缺失来源与待审边界。此命令只读公开样例，不执行 SQL。

第六阶段可用 `python -B -m scripts.check_roles --ad-example model-designer` 查看指定角色的虚构材料清单。实际需求的候选依据与使用声明见[工作流指南](workflow/README.md)。预览不派发任务，不读取个人库，除非另行授权并显式指定已审规范摘要。

| 版本 | 适用范围 |
| --- | --- |
| V1.2 | 离线建设个人数仓标准与广告专业知识库。新开发以 Hive SQL 3.1.2 为主，保留 Spark SQL。具体知识、业务规范、指标、词根和模型逐版另审 |
| V1.3 | 规划在用户明确授权后自动提交集群、监控任务、分析日志、回传脱敏结果、验证数据并反馈异常。当前没有执行授权 |
| 后续 | 部署广告离线数仓，按需接入调度及 Kafka、Flink SQL、StarRocks SQL |

把一份需求分成需求分析、模型设计、模型开发、独立质检和数据验证五次交付。主会话负责交接与汇总，Python 记录每个需求的版本、检查结果、反馈和审批。真实业务每个阶段都要由人明确批准。

**V1.1 新增[五角色协作样例](examples/agent_order/README.md)**，可查看[验收记录](docs/V1.1多Agent离线验收.md)。初始化后运行 `.venv/bin/python -m scripts.run_agent_demo`，Windows 使用 `.\.venv\Scripts\python.exe -m scripts.run_agent_demo`。预期 40 项断言相符、12 个补充场景符合预期。复算不调用 Agent 或数据库。原需求仍待 Spark 实测。

**V1.0 的返工演练也保留在第 2 节。** 演练会故意漏掉支付去重，展示 210 元如何被拦截、退回开发并修正为 150 元。它使用模拟角色和内存查询，没有数据库连接或真实审批。

**Windows 接手**先看[交接步骤](docs/项目交接说明.md)。以 main 为交接基线，保留本机未提交内容，按[隔离指南](docs/V1.2企业知识库隔离指南.md)复核第一阶段隔离。按[个人知识管理指南](docs/V1.2个人知识管理指南.md)复查本机个人范围。所有[分类草稿](docs/V1.2个人标准与广告分类草案.md)待用户逐项审核。

**正式新需求、知识查询及静态预检默认 Hive SQL 3.1.2。** 显式 `--dialect spark` 继续可用。虚构订单演练保持 Spark 默认。不要修改历史需求的引擎或将离线复算当作集群实测。

## 1. 准备环境

在可信项目副本根目录运行。准备 Python 3.11+、venv、pip 和 Git。**离线时先按[离线安装](docs/环境搭建指南.md#离线安装)禁用外部源，核对 SQLGlot 30.41.0 的 wheel 与 [requirements.txt](requirements.txt) 中的 SHA-256。** 缺包时停止首次引导。检查退出码、READY、测试总数及跳过原因。

| 平台 | 一次性初始化或复查 |
| --- | --- |
| macOS | `python3 -X utf8 scripts/bootstrap.py` |
| Windows | 在已按指南设置离线环境的 PowerShell 会话运行 `.\Start-Windows.cmd --no-pause` |

运行异常时按[环境搭建指南](docs/环境搭建指南.md)检查安装、依赖和路径。跨机使用[项目交接说明](docs/项目交接说明.md)。不要复制原机器的 .venv、账号或密钥。

## 2. 生成一份可审阅的订单报告

macOS 运行以下命令。Windows 将开头的 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`。

```bash
.venv/bin/python -m scripts.run_e2e_demo --dialect spark --export transfer/demo-spark
.venv/bin/python -m scripts.run_e2e_demo --dialect hive --export transfer/demo-hive
```

打开各导出目录的 README.md。先查看失败差异，再打开修正后的逐层记录和五份报告。期望状态为 ARCHIVED，4 笔订单、3 人下单、2 人支付、同日转化率 66.67%。同名目录会受保护，再次运行可改用新路径或省略 --export。两种方言都只在本地演练，详见[计算和执行边界](examples/order_payment/e2e/README.md)。

## 3. 开始自己的工作

| 你想做什么 | 入口 |
| --- | --- |
| 离线使用、复算与版本核对 | [V1.2 使用手册](docs/V1.2使用手册.md) · [系统验收](docs/V1.2离线验收.md) · [发布记录](docs/开发进度.md) |
| 手动新建、暂停、续跑、返工 | [V1 使用手册](docs/V1使用手册.md)和[当前工作流](workflow/README.md) |
| 让 Codex 按指定范围协助 | [日常提示词](docs/提示词手册.md)与[协作约定](AGENTS.md) |
| 查找适用词根、口径和字段血缘 | [知识库](knowledge/README.md) |
| 了解五个角色与六项技能 | [角色交接](docs/第三阶段角色与技能.md) |
| 检查提交、记录审批、验证结果、归档 | [工作流指南](workflow/README.md) |
| 静态检查 SQL 和查看安全限制 | [检查指南](validators/README.md) |
| 核对 13 项交付、测试证据和未验证项 | [V1 离线验收记录](docs/V1离线验收.md) |
| 了解长期方案及当前进度 | [架构评审](docs/第一阶段架构评审.md) · [开发方案](docs/开发方案.md) · [技术决策](docs/技术决策记录.md) · [开发进度](docs/开发进度.md) |

### 项目目录

| 路径 | 用途 |
| --- | --- |
| .codex/agents、.agents/skills | 项目角色和操作说明。可选 Hook 位于 .codex/hooks.json |
| config、knowledge、templates | 工作流和方言配置、知识目录、五阶段模板 |
| workflow、validators | 状态与证据管理、离线静态检查 |
| scripts、tests、examples、docs | 初始化、检查、自动化测试、虚构输入及说明 |
| requirements、transfer | 本机需求与历史、导出和迁移包，均不随 Git 传送 |

真实需求需指定业务域、企业依据、引擎版本与验证授权。当前配置不提供连接或写库能力。执行模拟审批不会为真实需求放行。
