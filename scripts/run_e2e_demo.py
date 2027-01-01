"""隔离演练。python -m scripts.run_e2e_demo [--dialect hive] [--export 新目录]"""
import argparse
import json
import re
import sqlglot
import shutil
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_framework import calculate
from scripts.check_environment import short_temp_parent
from scripts.enterprise_guard import copy_public, check_export, check_path, inspect_node
from scripts.check_knowledge import check_example, read_catalog
from scripts.order_queries import APPROVED, evaluate
from scripts.order_replay import diagnostics, materialize
from validators.contracts import document, physical_type
from workflow import artifacts, state as store
from workflow.engine import ROOT, Workflow, WorkflowError

ID = "DEMO-E2E-001"
SIDE = "DEMO-E2E-002"
DAY = "2026-01-15"
ANALYSIS, DESIGN, DEV, REVIEW, VALID = (
    "requirement_analysis", "model_design", "model_development", "quality_review", "data_validation")
ROLES = {ANALYSIS: "分析", DESIGN: "设计", DEV: "开发", REVIEW: "质检", VALID: "验证"}


# 固定演练协议。配置文件或本机目录不能扩展可导出范围。
DEMO_FILES = {
    "input": {"input.json", "README.md", "expected.json"},
    ANALYSIS: {"requirements.md", "metrics.json", "dependencies.json", "mapping.md", "questions.md"},
    DESIGN: {"design.md", "schema.sql", "dictionary.json", "lineage.json", "reuse.md"},
    DEV: {"implementation.md", "schedule.md", "init.sql", "dwd.sql", "dws.sql", "ads.sql"},
    REVIEW: {"review.md", "issues.json"},
    VALID: {"validation.md", "checks.sql", "assertions.json", "results.json", "rows.json", "differences.json"},
}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def write(folder, name, content):
    raw = content.encode("utf-8") if isinstance(content, str) else store.encode(content)
    store.atomic(folder / name, raw)


def read(path):
    return json.loads(path.read_bytes())


def design_dictionary(path, models):
    """物理字典只提供分区和列。模型粒度、键与复用说明由既有模型提供。"""
    try:
        raw = document(check_path(path).read_bytes())
    except (ValueError, RecursionError):
        raise RuntimeError("演练源字典无效或包含重复键") from None
    require(isinstance(raw, dict) and raw.keys() == {"tables"}, "演练源字典顶层字段异常")
    tables = raw["tables"]
    require(isinstance(tables, dict) and tables.keys() == models.keys(), "演练模型与字典范围不一致")
    result = {}
    for name, model in models.items():
        record = tables[name]
        require(isinstance(record, dict) and record.keys() == {"partition", "columns"}
                and record["partition"] == "dt", "演练源字典表属性或分区异常")
        columns = record["columns"]
        require(isinstance(columns, list) and all(
            isinstance(c, dict) and c.keys() == {"name", "type"}
            and isinstance(c["name"], str) and physical_type(c["type"]) is not None
            for c in columns), "演练源字典列属性或类型异常")
        names = [c["name"] for c in columns]
        require(len(names) == len(set(names)) and set(names) == set(model["fields"]) | {"dt"},
                "演练源字典字段与模型不一致")
        result[name] = dict(model, partition="dt", columns=columns)
    return {"tables": result}


def isolate(root):
    copy_public(ROOT, root, "knowledge", "config", "templates", "docs", "validators", "workflow",
                ".codex/agents", ".agents/skills", "examples/order_payment")


class Replay:
    def __init__(self, root, dialect):
        self.root, self.dialect = root, dialect
        self.events = {}
        self.flow = Workflow(root, demo_files=DEMO_FILES, demo_events=self.events)
        self.folder = self.flow.folder(ID)
        self.sample = root / "examples/order_payment"
        self.sql = self.sample / "e2e"
        self.metrics, self.columns = check_example(root, read_catalog(root)[0])
        self.data = read(self.sample / "input.json")
        self.expected = read(self.sample / "expected.json")
        require(self.data["dt"] == self.expected["dt"] == DAY, "输入、预期与演练脚本的日期不一致")
        self.model = read(root / "knowledge/models/order_payment.json")["models"]
        self.model.pop("dim_user")
        self.reference = calculate(self.data)

    def step(self, action, **kwargs):
        self.state = self.flow.execute(ID, action, revision=self.state["revision"], **kwargs)
        return self.state

    def start(self, stage):
        self.step("start", stage=stage, actor="模拟" + ROLES[stage])
        item = self.state["stages"][stage]
        self.out = self.folder / item["directory"]
        self.header = f"# {ROLES[stage]} · {ID} · v{item['version']} · {self.dialect} · 模拟演练\n\n"
        if item["upstream"]:
            self.header += "上游版本 " + "、".join(item["upstream"].values()) + "\n\n"

    def decide(self, action="approve", note="演练关卡通过，仅用于测试"):
        stage = self.state["current_stage"]
        return self.step(action, stage=stage, version=self.state["stages"][stage]["version"],
                         actor="模拟业务审核", note=note)

    def blocked(self, action, reason, **kwargs):
        try:
            self.step(action, **kwargs)
        except WorkflowError as exc:
            require(reason in str(exc), f"出现非预期错误 {exc}")
            self.state = self.flow.execute(ID)
            return
        raise RuntimeError(f"{action} 未按预期阻断")

    def analysis(self):
        self.start(ANALYSIS)
        for attempt in (1, 2):
            metrics = self.metrics.copy()
            if attempt == 1:
                metrics["conversion_pct"] = {"name": "转化率", "formula": None}
            write(self.out, "requirements.md", self.header +
                  f"按北京时间 {DAY} 统计全站日指标。金额以分计，不扣退款。\n\n" +
                  "\n".join(f"- {v['name']}：{v['formula'] or '分母未确认，禁止进入设计'}" for v in metrics.values()))
            write(self.out, "metrics.json", metrics)
            write(self.out, "dependencies.json", read(self.root / "knowledge/metadata/order_payment.json"))
            write(self.out, "mapping.md", "下单看 order_dt，支付看 pay_dt。payment_id 去重，order_id 多对一取用户。"
                  "明细与退款各自一对多，禁止直接汇总联表金额。地区与渠道仅有当前值，用户类型无来源。")
            write(self.out, "questions.md", "转化率分母未定义，需退回分析。" if attempt == 1 else
                  "演练据样例说明确定分母为当日下单人数，分子为同日交集。零分母返回空。")
            self.step("submit")
            if attempt == 1:
                self.blocked("start", "跳过", stage=DESIGN, actor="模拟设计")
                self.decide("reject", "转化率分母未定义，请补充")
                self.start(ANALYSIS)
        self.decide()

    def design(self):
        dictionary = design_dictionary(self.sql / "dictionary.json", self.model)
        self.start(DESIGN)
        write(self.out, "design.md", self.header +
              "采用 DWD 支付事实、DWS 用户日汇总、ADS 全站日概览。表均按 dt 每日静态覆盖。"
              "迟到支付按支付日重建三层，历史订单保留用户映射。演练只保存本次快照，无生产保留期。\n\n" +
              "\n".join(f"- {k}，{v['grain']}，键 {', '.join(v['key'])}" for k, v in self.model.items()))
        write(self.out, "schema.sql", (self.sql / "schema.sql").read_text(encoding="utf-8"))
        write(self.out, "dictionary.json", dictionary)
        write(self.out, "lineage.json", {k: v for k, v in self.columns.items() if k.split(".")[0] in self.model})
        write(self.out, "reuse.md", "复用订单词根和候选模型。ODS 订单直接提供当日下单人群，"
              "DWD 提供支付人群，DWS 全外连接保留仅支付历史订单的用户。当前属性仅用于样例切片。")
        self.step("submit")
        self.decide()

    def develop(self, faulty):
        self.start(DEV)
        for name in ("init", "dwd", "dws", "ads"):
            sql = (self.sql / (name + ".sql")).read_text(encoding="utf-8")
            if faulty and name == "dwd":
                require(sql.count("SELECT DISTINCT") == 1, "演练缺陷注入位置已变更")
                sql = sql.replace("SELECT DISTINCT", "SELECT")
            write(self.out, name + ".sql", sql)
        digest = self.state["stages"][DESIGN]["files"]["schema.sql"]
        write(self.out, "implementation.md", self.header + f"DDL 摘要 {digest}。ORC，静态日期 {DAY}。"
              "先检查支付键冲突，按支付事件取唯一订单映射，再按用户汇总。"
              "只在内存演练查询部分，另以 Python 分层复算。\n\n" +
              ("故障注入版本，保留重复上报，用于演练对账失败。" if faulty else
               "修正版本，先排除冲突，再以 DISTINCT 消除完全相同的上报。"))
        write(self.out, "schedule.md", "先按 schema.sql 建表。每次先查 init.sql，存在冲突即停止。"
              "按 dwd.sql → dws.sql → ads.sql 覆盖同日分区。迟到或失败从最早受影响层重跑。")
        if faulty:
            paused = self.step("pause", note="模拟中断")
            self.flow = Workflow(self.root, demo_files=DEMO_FILES, demo_events=self.events)
            self.state = self.flow.execute(ID)
            require(self.state == paused, "暂停状态没有完整恢复")
            self.step("resume")
            require(self.folder / self.state["stages"][DEV]["directory"] == self.out, "恢复到错误目录")
        self.step("submit")
        self.decide()

    def review(self, faulty):
        self.start(REVIEW)
        checks = self.state["stages"][DEV]["checks"]
        write(self.out, "review.md", self.header +
              "角色分离演练，未调用独立人员或模型。只核对静态报告和样例关联风险。\n\n"
              f"静态检查 {checks['parser']}，发现 {len(checks['issues'])} 项。"
              f"分区资料不足 {checks['partition_metadata_missing']}。\n\n"
              "MOD002 按支付键、用户日、全站日逐层复核。MOD003 复用候选定义。"
              f"支付直接关联明细会放大至 {diagnostics(self.data)['exploded_cents']} 分，开发脚本不连接明细。"
              "DQ001 至 DQ003 交离线复算验证，生产引擎和独立审查均未完成。\n\n" +
              ("特意模拟漏检重复流水，验证后续对账能否拦截。" if faulty else
               "复查 dwd.sql 的 DISTINCT 和 init.sql 的冲突检查，重新核对金额。"))
        write(self.out, "issues.json", [{"code": "METADATA_GAP", "status": "open", "severity": "warning",
              "evidence": "样例无 ODS 落地分区元数据，不能确认真实扫描范围", "file": "dwd.sql",
              "rework": DEV}])
        self.step("submit")
        self.decide()

    def validate(self, faulty):
        self.start(VALID)
        targets = {k: self.expected[k] for k in self.metrics}
        targets.update(duplicate_payments=0, missing_fields=0, source_cents=self.expected["pay_cents"])
        purposes = {k: v["name"] for k, v in self.metrics.items()}
        purposes.update(duplicate_payments="支付流水重复数", missing_fields="支付必填缺失行数",
                        source_cents="来源去重支付金额（分）")
        plan = {key: dict(expected=value, purpose=purposes[key], basis="样例 expected.json 和数据质量规范",
                          script="checks.sql", partition=DAY, engine=self.dialect, compare="eq", tolerance=0)
                for key, value in targets.items()}
        write(self.out, "assertions.json", plan)
        write(self.out, "checks.sql", (self.sql / "checks.sql").read_text(encoding="utf-8"))
        write(self.out, "validation.md", self.header + "校验计划已生成，等待独立的离线数值证据。")
        self.step("submit")
        require(self.state["status"] == "WAITING_RESULT", "未等待验证结果")
        self.blocked("approve", "没有待审批", stage=VALID, version=self.state["stages"][VALID]["version"],
                     actor="模拟审核", note="缺少证据探测")
        binding = self.state["stages"][VALID]["result_binding"]
        dev = self.state["stages"][DEV]
        rows = materialize(self.data, deduplicate=not faulty)
        scripts = {name: (self.folder / dev["directory"] / name).read_bytes()
                   for name in APPROVED if name != "checks.sql"}
        scripts["checks.sql"] = (self.out / "checks.sql").read_bytes()
        actual = evaluate(self.data, scripts, self.dialect)
        require(actual == rows["actual"], "查询结果与 Python 分层复算不一致")
        rows["actual"] = actual
        report = dict(**binding, actual=actual, source="SQLGlot 内存查询和 Python 分层交叉复算，未执行目标引擎 SQL",
                      engine_version="offline-sqlglot-" + sqlglot.__version__,
                      executed_at=store.now(), target_engine_executed=False, in_memory_queries=True, development_run=dev["run"],
                      script_hashes=dev["files"], input_hashes=dev["inputs"])
        write(self.out, "results.json", report)
        write(self.out, "rows.json", rows)
        diff = {k: {"expected": targets[k], "actual": actual[k]} for k in targets
                if (type(targets[k]), targets[k]) != (type(actual[k]), actual[k])}
        write(self.out, "differences.json", dict(differences=diff, rework=DEV if diff else None))
        write(self.out, "validation.md", self.header +
              "SQLGlot 仅在内存中求值查询部分，最终 DECIMAL 格式由 Python 处理。未运行目标引擎。\n\n"
              "| 指标 | 预期 | 复算 |\n| --- | --- | --- |\n" +
              "".join(f"| {purposes[k]} | {v} | {actual[k]} |\n" for k, v in targets.items()) +
              ("\n支付流水重复，退回开发。保留本版结果与差异。" if diff else "\n全部离线断言一致，仅限模拟验收。"))
        if faulty:
            require(set(diff) == {"pay_cents", "duplicate_payments"} and
                    actual["pay_cents"] == self.expected["raw_pay_cents"], "未复现预期的重复流水差异")
            self.blocked("submit", "断言未通过 pay_cents")
            rejected = self.flow.execute(ID, "history")[-1]
            require(rejected["action"] == "result_rejected" and self.state["status"] == "WAITING_RESULT",
                    "对账失败未保留")
            key = rejected["details"]["invalid_result"]["results.json"]
            require(read(self.folder / "history/blobs" / key) == report, "失败证据无法追溯")
            self.step("rework", target=DEV, actor="模拟业务审核",
                      note=f"支付未去重，{actual['pay_cents']} 分与预期 {targets['pay_cents']} 分不符")
            require(all(self.state["stages"][k]["status"] == "INVALIDATED" for k in (DEV, REVIEW, VALID)),
                    "开发返工未使下游失效")
        else:
            require(not diff and self.reference == self.expected, "最终指标或独立基准与预期不符")
            self.step("submit")
            self.decide()
        return rows

    def verified_history(self):
        history = self.flow.execute(ID, "history")
        require([artifacts.digest(store.encode(event)) for event in history] == self.events[ID],
                "演练历史与写入时的事件不匹配")
        return history

    def run(self):
        self.state = self.flow.create(ID, "虚构订单五阶段演练", self.sample / "input.json",
                                      DAY, demo=True, dialect=self.dialect)
        self.data = read(self.folder / "00_input/input.json")
        for filename in ("README.md", "expected.json"):
            shutil.copyfile(self.sample / filename, self.folder / "00_input" / filename)
        self.flow.create(SIDE, "独立需求隔离探测", self.sample / "README.md", DAY, demo=True)
        self.flow.execute(SIDE, "start", revision=1, actor="模拟分析")
        other = self.flow.execute(SIDE, "pause", revision=2)
        self.analysis()
        self.design()
        self.develop(True)
        self.review(True)
        failed = self.validate(True)
        self.develop(False)
        self.review(False)
        final = self.validate(False)
        self.step("archive")
        require(self.state["status"] == "ARCHIVED" and self.flow.execute(SIDE) == other,
                "归档失败或影响另一个需求")
        history = self.verified_history()
        decisions = [e["details"]["decision"] for e in history if e["action"] == "approve"]
        require(all(d["demo"] for d in decisions) and len(self.state["archive"]["versions"]) == 5,
                "审批必须为五阶段模拟决定")
        paths = {k: v["directory"] for k, v in self.state["stages"].items()}
        return dict(id=ID, demo=True, dialect=self.dialect, status=self.state["status"],
                    target_engine_executed=False, in_memory_queries=True, independent_review=False, active_versions=paths,
                    simulated_approvals=len(decisions), events=[e["action"] for e in history],
                    failed=failed["actual"], final=final["actual"], segments=final["segments"],
                    diagnostics=diagnostics(self.data), paused_other_unchanged=True)


def report(summary, target):
    paths = summary["active_versions"]
    failed = sorted((target / ID / "05_validation").iterdir())[0].name
    first = f"{ID}/05_validation/{failed}"
    last = f"{ID}/{paths[VALID]}"
    lines = [
        f"# 订单数仓演练 · {summary['dialect']} · {DAY}",
        "虚构数据，模拟归档。五个有效阶段，七次模拟批准，其中两次因返工失效。"
        "未执行目标引擎，未调用真实独立审查人。",
        "## 对账证据",
        "| 检查 | 漏去重 | 修正后 |", "| --- | ---: | ---: |",
    ]
    for field, label in (("order_count", "订单数"), ("order_users", "下单人数"),
                         ("pay_users", "支付人数"), ("pay_cents", "支付金额（分）"),
                         ("source_cents", "源端去重金额（分）"), ("duplicate_payments", "重复流水数"),
                         ("missing_fields", "必填缺失行数"), ("conversion_pct", "同日转化率（%）")):
        lines.append(f"| {label} | {summary['failed'][field]} | {summary['final'][field]} |")
    lines.extend(["", f"[查看失败差异]({first}/differences.json) · [查看修正后各层记录]({last}/rows.json)",
                  "", "## 五阶段有效交付", ""])
    for stage, name in zip((ANALYSIS, DESIGN, DEV, REVIEW, VALID),
                           ("requirements.md", "design.md", "implementation.md", "review.md", "validation.md")):
        lines.append(f"- [{ROLES[stage]}]({ID}/{paths[stage]}/{name})")
    lines.extend(["", "## 故障与恢复", "",
                  "首次分析缺少转化率分母，驳回后补充。开发暂停后重新加载同一版本，另一需求保持暂停。"
                  "验证计划缺少结果时不能批准。首轮提交重复计入 P2，保留失败快照后退回开发，"
                  "重做开发、质检、验证并完成模拟归档。",
                  "", f"[事件摘要](summary.json) · [归档状态]({ID}/state.json) · [完整事件记录]({ID}/history/)",
                  "", "查询部分由 SQLGlot 在内存中计算，Python 独立复算。实际集群分区、精度、"
                  "执行计划及用户类型未验证。地区与渠道使用样例当前属性。"])
    return "\n".join(lines) + "\n"


def export_run(demo, destination):
    """预检全部轮次，从核实的快照重建，不把当前工作文件作为发布来源。"""
    history = demo.verified_history()
    require(history[-1]["state"] == demo.state and demo.state["demo"]
            and demo.state["status"] == "ARCHIVED", "演练归档历史不匹配")
    rules = artifacts.rules(demo.root, demo.state, demo.flow.specs.values())
    expected = {stage: artifacts.manifest(group) for stage, group in rules.items()}
    output = {"state.json": store.encode(demo.state)}
    deliveries = {}
    blobs = set()

    def collect(directory, group, allowed):
        require(group.keys() <= allowed, "归档含清单外记录")
        for name, key in group.items():
            path = f"{directory}/{name}"
            require(deliveries.setdefault(path, key) == key, "同轮交付摘要不一致")
            blobs.add(key)

    for revision, event in enumerate(history, 1):
        state = event["state"]
        require(state["id"] == ID and state["demo"] and state["revision"] == revision, "演练事件不匹配")
        output[f"history/{revision:08d}.json"] = store.encode(event)
        collect("00_input", state["initial_input"], DEMO_FILES["input"])
        for stage, item in state["stages"].items():
            if not item.get("directory"):
                continue
            directory = item["directory"]
            require(re.fullmatch(r"v[0-9]{4}-[0-9a-f]{12}", item["run"])
                    and directory == demo.flow.specs[stage]["directory"] + "/" + item["run"],
                    "演练版本目录无效")
            require(item["rules"] == expected[stage], "演练规则快照不符")
            blobs.update(item["rules"].values())
            require(item["inputs"].keys() == DEMO_FILES["input"], "演练输入清单不完整")
            collect("00_input", item["inputs"], DEMO_FILES["input"])
            if item.get("approval") or item["status"] in {"PENDING_APPROVAL", "REJECTED"}:
                require(item["files"].keys() == DEMO_FILES[stage], "演练交付清单不完整")
            for group in ("files", "partial"):
                collect(directory, item.get(group, {}), DEMO_FILES[stage])
        if "invalid_result" in event["details"]:
            evidence = event["details"]["invalid_result"]
            require(evidence.keys() == DEMO_FILES[VALID], "失败轮次证据不完整")
            collect(state["stages"][VALID]["directory"], evidence, DEMO_FILES[VALID])

    for key in blobs:
        require(re.fullmatch("[0-9a-f]{64}", key), "演练快照摘要格式错误")
        name = "history/blobs/" + key
        data = check_path(demo.folder / name, boundary=demo.folder).read_bytes()
        require(artifacts.digest(data) == key, "演练快照损坏")
        output[name] = data
    for name, key in deliveries.items():
        frozen = output["history/blobs/" + key]
        require(check_path(demo.folder / name, boundary=demo.folder).read_bytes() == frozen,
                "工作文件与演练快照不一致")
        output[name] = frozen
    demo.export_manifest = {f"{ID}/{name}": key for name, key in artifacts.manifest(output).items()}
    for name, data in output.items():
        store.atomic(destination / name, data)


def verify_bundle(bundle, expected):
    """发布前独立核对暂存目录，清单外文件不读取正文。"""
    check_path(bundle)
    parents = {p.as_posix() for name in expected for p in Path(name).parents}
    pending = [bundle]
    remaining = dict(expected)
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(bundle).as_posix()
            if inspect_node(path):
                require(name in parents, "导出存在清单外目录")
                pending.append(path)
            else:
                require(name in remaining and artifacts.digest(path.read_bytes()) == remaining.pop(name),
                        "导出文件清单或内容不匹配")
    require(not remaining, "导出交付不完整")


def run(dialect="spark", export=None):
    if export is not None:
        target = Path(export)
        check_export(target)
        if target.resolve().is_relative_to((ROOT / "requirements").resolve()):
            raise ValueError("演练导出不得进入正式需求目录")
        if target.exists():
            raise FileExistsError(f"导出目录已存在 {target}")
    parent = short_temp_parent(tempfile.gettempdir(), sys.prefix if sys.prefix != sys.base_prefix else None,
                               sys.platform == "win32")
    with tempfile.TemporaryDirectory(prefix="ai-dw-e2e-", dir=parent) as temp:
        root = Path(temp) / "离线 订单演练"
        isolate(root)
        demo = Replay(root, dialect)
        summary = demo.run()
        if export is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            check_path(target.parent)
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".dw-") as staging:
                bundle = Path(staging) / "bundle"
                export_run(demo, bundle / ID)
                extra = {"summary.json": store.encode(summary),
                         "README.md": report(summary, bundle).encode("utf-8")}
                for name, data in extra.items():
                    store.atomic(bundle / name, data)
                expected = demo.export_manifest | artifacts.manifest(extra)
                verify_bundle(bundle, expected)
                if target.exists():
                    raise FileExistsError("演练导出目录已存在")
                bundle.rename(target)
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialect", choices=["spark", "hive"], default="spark")
    parser.add_argument("--export", type=Path, help="导出至不存在的新目录")
    try:
        print(json.dumps(run(**vars(parser.parse_args())), ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        sys.exit(f"演练未完成 {exc}")
