# AI 数仓

本项目计划用 Codex 和 Python 建设可审核、可返工、可续跑的数仓研发流程。当前可以在本地检查配置、复算虚构订单并导出五阶段模板。业务工作流的建设进度见[开发进度](docs/开发进度.md)。

## 第七阶段离线演练

按[订单演练指南](examples/order_payment/e2e/README.md)运行两种方言的五阶段模拟流程。默认使用临时目录，可选择导出报告和版本证据。真实业务审批和目标引擎执行仍需单独确认。

## Windows 快速接手

在 Windows 上安装 Python 3.11+ 和 Codex。用可信副本打开包含 AGENTS.md 的项目根目录，双击 **Start-Windows.cmd**。出现 READY 后在 Codex 打开该目录，发送“按项目交接说明恢复上下文，从开发进度中的待办继续”。[换机说明](docs/项目交接说明.md)列出了检查步骤、审批状态与离线包范围。

## 工作流引擎

先按[环境搭建指南](docs/环境搭建指南.md)安装依赖，运行 `.venv/bin/python -m workflow.cli --help`（Windows 使用 `.\.venv\Scripts\python.exe`）。[工作流指南](workflow/README.md)提供建档、审核、暂停、返工、验证和归档命令。每个需求的状态在本地 requirements 目录，需独立安全备份。

## SQL 检查

运行 `.venv/bin/python -m validators examples/sql_checks/checks.sql --demo`。查看[检查指南](validators/README.md)了解 9 项静态规则、人工复核项及可选命令拦截。检查不执行 SQL。

## 离线体验

用 Python 3.11+ 在根目录运行 `python3 scripts/check_framework.py`，Windows 使用 `py -3 scripts/check_framework.py`。预期得到 4 笔订单、3 名下单用户、2 名支付用户、去重后 150 元。

附加 `--export requirements/DEMO-001` 可将输入和五份草稿导出到新目录。已有目录会保留。工具不生成审批记录，不连接数据库。详见[订单样例](examples/order_payment/README.md)和[操作说明](docs/环境搭建指南.md)。

## 角色与技能

[五个角色与六项技能](docs/第三阶段角色与技能.md)已提供项目配置和只读演练。用 `python3 scripts/check_roles.py --demo` 预览交接。演示不调用模型，也不创建真实审批。

## 知识库

[十五类知识与维护说明](knowledge/README.md)包含项目约定和虚构订单样例。运行 `python3 scripts/check_knowledge.py --demo --metric conversion_pct` 追溯示例指标。正式需求需另行确认企业依据。

## 换电脑继续开发

1. 按[跨平台迁移指南](docs/跨平台迁移指南.md)用私有仓库或离线包取得副本，核对提交号。
2. 进入含 AGENTS.md 的目录，用 Python 3.11+ 运行初始化。macOS 使用 `python3 scripts/setup.py`，Windows PowerShell 使用 `py -3 scripts/setup.py`。检查与测试命令见[环境搭建指南](docs/环境搭建指南.md)。
3. 用 Codex 打开项目根目录，发送下方指令。详细交接步骤见[项目交接说明](docs/项目交接说明.md)。

> 读取 AGENTS.md 和项目交接说明，恢复上下文，按开发进度中记录的下一步继续工作。

## 项目资料

| 资料 | 用途 |
| --- | --- |
| [AGENTS.md](AGENTS.md) | 项目协作规则与审批边界 |
| [第一阶段架构评审](docs/第一阶段架构评审.md) | 环境调研、已批准架构与实施边界 |
| [开发进度](docs/开发进度.md) | 系统建设的八个阶段、验证记录与下一步 |
| [开发方案](docs/开发方案.md) | 技术架构、业务需求的五阶段流程和验收标准 |
| [技术决策记录](docs/技术决策记录.md) | 技术选择、原因及影响 |
| [提示词手册](docs/提示词手册.md) | 初始化、换机、接续和日常操作指令 |

Git 管理代码和文档。真实业务需求目录、数据库凭据及本机环境默认不参与同步。保留旧电脑上的工作副本，直到新机核对版本、完成测试并确认所需业务材料已单独交接。
