"""一个需求一个事件序列。每次命令重新核对前置版本。"""
import json
import re
import tempfile
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from uuid import uuid4

from scripts.check_roles import catalog, independent, valid_digests
from scripts.check_knowledge import read_catalog, resolve_dialect, validate_domain
from scripts.enterprise_guard import check_path
from validators import artifact_checker
from . import approval, artifacts, state as store
from .state import WorkflowError, ensure

ROOT = Path(__file__).resolve().parents[1]
RESTARTABLE = {"CREATED", "REJECTED", "INVALIDATED", "FAILED"}
FROZEN = {"PENDING_APPROVAL", "APPROVED"}
AD_DELIVERIES = {
    "input": {"brief.md"},
    "requirement_analysis": {"requirements.md", "metrics.json", "dependencies.json", "mapping.md", "questions.md"},
    "model_design": {"design.md", "schema.sql", "dictionary.json", "lineage.json", "reuse.md"},
    "quality_review": {"review.md", "issues.json"},
    "data_validation": {"validation.md", "checks.sql", "assertions.json", "results.json"},
}


def check_stage(files, state, rules, vocabulary):
    if state.get("ad_demo") and state["current_stage"] == "model_development":
        from .ad_development import check
        return check(files, state, rules)
    if state.get("ad_demo") and state["current_stage"] == "model_design":
        from .ad_design import check
        return check(files, state, rules)
    report = artifact_checker.run(files, state, rules, vocabulary=vocabulary)
    if state.get("ad_demo") and state["current_stage"] == "data_validation" and not report["blocked"]:
        from .ad_validation import check_sources
        check_sources(files["checks.sql"], state, rules)
    return report


class Workflow:
    def __init__(self, root=ROOT, *, demo_files=None, demo_events=None):
        self.demo_events = demo_events
        self.demo_files = demo_files
        self.root = Path(root).resolve()
        self.base = self.root / "requirements"
        ensure(not self.base.is_symlink(), "需求根目录不能是链接")
        self.specs = {s["id"]: s for s in catalog(self.root)}
        self.order = list(self.specs)

    def folder(self, name):
        ensure(re.fullmatch(r"[A-Z][A-Z0-9]*-[A-Z0-9-]{1,55}", name), "需求编号示例 REQ-001")
        folder = self.base / name
        ensure(not folder.is_symlink() and not (folder / "history").is_symlink(), "需求与历史目录不能是链接")
        ensure(not (folder / "history/blobs").is_symlink(), "快照目录不能是链接")
        return folder

    def create(self, name, title, source, partition, *, dialect=None, domain="", demo=False,
               personal=False, require_topic=None, ad_demo=False):
        if ad_demo:
            ensure(name.startswith("DEMO-ADS-") and demo and not domain and not personal
                   and not require_topic and dialect == "hive" and self.demo_files is None
                   and source is None and partition == "2026-01-01", "仅支持固定虚构广告演练")
        else:
            ensure(not name.startswith("DEMO-ADS-"), "广告演练须使用 create-ad-demo")
        read_catalog(self.root)
        dialect = resolve_dialect(self.root, dialect, demo)
        if domain:
            validate_domain(domain)
        ensure(require_topic is None or personal, "必要主题须使用个人范围")
        if personal:
            from scripts.personal_knowledge import dependencies, load
            ensure(not demo and domain, "个人需求需指定正式业务域")
            required = dependencies(load(self.root), domain, dialect, require_topic)
        folder = self.folder(name)
        ensure(title.strip() and dialect in ("spark", "hive"), "缺少标题或方言无效")
        ensure(date.fromisoformat(partition).isoformat() == partition, "日期格式应为 yyyy-MM-dd")
        ensure(demo == name.startswith("DEMO-") and (not demo or not domain),
               "演练必须使用 DEMO- 编号并与正式业务域隔离")
        with store.locked(self.base, name):
            ensure(not folder.exists(), "需求目录已存在，禁止覆盖")
            if ad_demo:
                source = Path("brief.md")
                data = artifacts.AD_BRIEF
            else:
                source = Path(source)
                ensure(source.is_file() and not source.is_symlink(), "请指定一个普通需求文件")
                if self.demo_files is not None:
                    ensure(demo and source.name in self.demo_files["input"], "非法演练输入")
                data = check_path(source).read_bytes()
            ensure(data.strip(), "原始输入不能为空")
            ensure(source.name not in {".DS_Store", "Thumbs.db", "Desktop.ini"}, "无效输入")
            with tempfile.TemporaryDirectory(dir=self.base) as temp:
                draft = Path(temp) / name
                store.atomic(draft / "00_input" / source.name, data)
                for spec in self.specs.values():
                    (draft / spec["directory"]).mkdir()
                state = dict(id=name, title=title, revision=0, partition=partition, dialect=dialect,
                             domain=domain, demo=demo, status="CREATED", current_stage=self.order[0],
                             stages={s: dict(status="CREATED", version=0) for s in self.order})
                if personal:
                    state.update(personal=True, required_topics=required)
                if ad_demo:
                    state["ad_demo"] = True
                state["initial_input"] = artifacts.save(draft, {source.name: data})
                self._commit(draft, state, "create")
                draft.rename(folder)
            return state

    def _commit(self, folder, state, action, **details):
        raw = store.commit(folder, state, action, **details)
        if self.demo_events is not None and state["demo"]:
            self.demo_events.setdefault(state["id"], []).append(artifacts.digest(raw))

    def _capture(self, path, stage, state):
        allowed = self.demo_files[stage] if self.demo_files is not None else None
        if state.get("ad_demo"):
            if stage == "model_development":
                from .ad_development import DELIVERIES
                allowed = DELIVERIES
            else:
                ensure(stage in AD_DELIVERIES, "广告演练交付阶段未知")
                allowed = AD_DELIVERIES[stage]
        return artifacts.capture(path, allowed)

    def _work(self, folder, stage, item):
        parent = folder / self.specs[stage]["directory"]
        ensure(not parent.is_symlink() and parent.is_dir(), "阶段目录异常")
        path = parent / item["run"]
        ensure(path.parent == parent and not path.is_symlink(), "版本路径异常")
        return path

    @staticmethod
    def _verify_ad_snapshot(folder, item):
        for digest in {*item["inputs"].values(), *item["rules"].values(), *item["files"].values(),
                       *item.get("plan_report", {}).values()}:
            blob = check_path(folder / "history/blobs" / digest, boundary=folder)
            ensure(artifacts.digest(blob.read_bytes()) == digest, "演练交付或依据快照损坏")

    def _invalidate(self, state, stage):
        start = self.order.index(stage)
        for key in self.order[start:]:
            item = state["stages"][key]
            if item["version"]:
                item["status"] = "INVALIDATED"
                item.pop("approval", None)
                item.pop("citations", None)
                # 旧绑定仅随历史事件保留，当前状态不再向执行端展示失效版本。
                item.pop("result_binding", None)
        state.update(current_stage=stage, status="INVALIDATED")
        state.pop("paused_from", None)

    def _drift(self, folder, state, inputs, rules):
        for stage in self.order:
            item = state["stages"][stage]
            if item["status"] in RESTARTABLE:
                break
            if stage == "quality_review" and not independent(
                    state["stages"]["model_development"].get("author"), item.get("author")):
                return stage, "请重新核实开发与质检的独立身份"
            if item["inputs"] != artifacts.manifest(inputs):
                return stage, "原始输入已变更"
            if not artifacts.same_rules(item["rules"], rules[stage]):
                if not (state.get("ad_demo") and stage in {"model_design", "model_development", "quality_review"}
                        and item["status"] == "APPROVED"):
                    return stage, "配置、知识或模板已变更"
                from .ad_validation import compatible_upstream
                if not compatible_upstream(stage, item["rules"], rules[stage]):
                    return stage, "广告上游规则已变更"
            path = self._work(folder, stage, item)
            if not path.is_dir():
                return stage, "工作目录缺失"
            if item["status"] in FROZEN | {"WAITING_RESULT"}:
                current = artifacts.manifest(self._capture(path, stage, state))
                if item["status"] == "WAITING_RESULT":
                    current = {k: current.get(k) for k in ("checks.sql", "assertions.json")}
                if current != item["files"]:
                    return stage, "提交文件变更或缺失"
        return None

    def execute(self, name, action="status", *, stage="", version=None, actor="", note="",
                target="", revision=None, require_topic=None, no_dependencies=False, reference="",
                cite=None, match=None):
        ensure(cite is None or (action == "submit" and valid_digests(cite)),
               "仅送审时接受不重复的本轮完整引用码")
        ensure(match is None or (action == "references" and valid_digests([match])),
               "仅引用查询时接受完整个人版本摘要")
        references = action == "references"
        folder = self.folder(name)
        ensure(folder.is_dir(), "需求不存在")
        with store.locked(self.base, name), ExitStack() as locks:
            if action == "history":
                return [json.loads(p.read_bytes()) for p in store.records(folder)]
            state = store.load(folder)
            if state.get("ad_demo"):
                ensure(self.demo_files is None and state["id"] == name and name.startswith("DEMO-ADS-"),
                       "广告演练不可与订单演练混用")
                if action != "status":
                    ensure(type(revision) is int and revision == state["revision"], "请核对广告演练修订号")
            # 旧版失败或驳回事件可能携带绑定。只清理当前视图，不回写历史事件。
            for entry in state["stages"].values():
                if entry["status"] in RESTARTABLE:
                    entry.pop("result_binding", None)
            if state["status"] == "ARCHIVED":
                ensure(action == "status", "已归档，不能再流转")
                return state
            inputs = self._capture(folder / "00_input", "input", state) if (folder / "00_input").exists() else {}
            vocabularies = {}
            # 固定顺序为需求锁、个人登记锁。交互式 rebind 不持有登记锁等待输入。
            protected = state.get("personal") and action in {"submit", "approve", "archive", "references"}
            checked_day = None
            if protected:
                from scripts.personal_knowledge import utc_day
                checked_day = utc_day()

            keys = [] if references or cite is not None else None
            if keys is not None:
                ensure(type(revision) is int and revision == state["revision"]
                       and stage == state["current_stage"], "请核对当前阶段与最新修订号")
            rules = artifacts.rules(self.root, state, self.specs.values(), vocabularies=vocabularies,
                                    hold=locks if protected else None, personal_keys=keys)
            drift = self._drift(folder, state, inputs, rules)
            if drift and references:
                # 预览只报告影响。由原 status 路径执行失效及历史记录。
                return dict(action="refresh_status", earliest=drift[0], reason=drift[1], options=[])
            if drift:
                self._invalidate(state, drift[0])
                self._commit(folder, state, "invalidate", stage=drift[0], reason=drift[1])
                if action != "status":
                    raise WorkflowError(f"{drift[0]} {drift[1]}，关联审批已失效，请重新开始")
            if action == "status":
                return state
            if revision is not None:
                ensure(revision == state["revision"], "状态已更新，请刷新版本")
            if action == "rebind":
                from scripts.personal_knowledge import confirm_rebind, dependencies, load
                ensure(state.get("personal") and revision is not None and not state.get("paused_from"),
                       "仅未暂停的个人需求可按最新修订调整依赖")
                ensure(bool(require_topic) != bool(no_dependencies), "请指定完整依赖或明确解除依赖")
                new = {} if no_dependencies else dependencies(
                    load(self.root), state["domain"], state["dialect"], require_topic)
                old = state.get("required_topics")
                ensure(old != new, "必要主题未变更")
                token = confirm_rebind(name, revision, old, new, actor, reference)
                state["required_topics"] = new
                changed = [s for s in self.order if old is None or
                           old.get(self.specs[s]["role"]) != new.get(self.specs[s]["role"])]
                if changed and state["stages"][changed[0]]["version"] and (
                        self.order.index(changed[0]) <= self.order.index(state["current_stage"])):
                    self._invalidate(state, changed[0])
                self._commit(folder, state, "rebind", actor=actor, reference=reference, decision=token)
                return state
            current = state["current_stage"]
            if stage:
                ensure(stage == current, "不允许跳过当前阶段")
            idx = self.order.index(current)
            for key in self.order[:idx]:
                prior = state["stages"][key]
                ensure(prior["status"] == "APPROVED" and prior.get("approval"), "缺少上游审批")
                if state.get("ad_demo"):
                    decision = prior["approval"]
                    ensure(decision.get("stage") == key and decision.get("demo") is True
                           and all(decision.get(k) == prior[k] for k in ("version", "run", "files")),
                           "演练上游审批与交付版本不一致")
                    self._verify_ad_snapshot(folder, prior)
                    if key in {"model_design", "model_development", "quality_review"}:
                        # 仅复算已审批的冻结交付，不采用下游目录的副本。
                        frozen = {k: (folder / "history/blobs" / v).read_bytes() for k, v in prior["files"].items()}
                        if key == "quality_review":
                            from .ad_review import check_issues
                            check_issues(frozen["issues.json"])
                            ensure(artifacts.check_delivery(frozen, self.specs[key], "") == prior["open_issues"],
                                   "质检问题与已审结论不一致")
                        report = check_stage(frozen, state | {"current_stage": key}, rules[key], None)
                        ensure(not report["blocked"] and report == prior["checks"], f"广告上游复算不一致 {key}")
            item = state["stages"][current]
            spec = self.specs[current]
            status = state["status"]
            details = dict(stage=current, actor=actor.strip(), note=note.strip())
            if references:
                ensure(status in {"RUNNING", "WAITING_RESULT"} and item["status"] == status,
                       "只可查询当前运行或等待结果的版本")
                missing = next((s for s in self.order[:idx+1] if "personal.required_missing" in rules[s]), None)
                if missing:
                    return dict(action="clarify", earliest=missing, reason="必要知识缺失、失效或争议", options=[])
                if current in {"model_design", "model_development"} and not state["demo"]:
                    if not (vocabularies.get(current) or artifact_checker.read_roots(rules[current])):
                        return dict(action="clarify", earliest=current, reason="缺少正式词根", options=[])
                options = artifacts.reference_options(state, spec, rules[current], keys, match=match)
                if protected:
                    ensure(utc_day() == checked_day, "个人知识核验跨日，请刷新")
                return dict(action="check_sources", stage=current, revision=revision, role=spec["role"],
                            run=item["run"], demo=state["demo"], dialect=state["dialect"],
                            domain=state["domain"], options=options, cited=item.get("citations", []))
            if action in {"submit", "approve", "archive"}:
                ensure(not any("personal.required_missing" in rules[s] for s in self.order[:idx+1]),
                       "必要知识未生效、已过期、已停用或冲突待澄清。请补齐依据或经人工复核调整依赖")
            if action == "start":
                ensure(status in RESTARTABLE, "当前状态不能启动")
                if state.get("ad_demo"):
                    ensure(current in {"requirement_analysis", "model_design", "model_development",
                                       "quality_review", "data_validation"}, "广告演练阶段未知")
                    ensure(actor == spec["role"], "广告演练需按当前角色交接")
                    ensure(inputs == {"brief.md": artifacts.AD_BRIEF}, "广告演练输入不匹配")
                ensure(inputs and all(b.strip() for b in inputs.values()), "输入缺失或为空")
                ensure(actor.strip(), "请记录执行者")
                if not state["demo"] and current == "model_development":
                    if state.get("personal"):
                        vocabulary = vocabularies.get(current)
                        ensure(vocabulary is not None and "personal.required_missing" not in rules[current]
                               and vocabulary.digest == state["stages"]["model_design"]["checks"].get("roots_sha256"),
                               "正式开发缺少与已审设计一致的个人标准词根或必要知识")
                    else:
                        ensure(artifact_checker.read_roots(rules[current]),
                               "正式开发缺少适用的已生效企业词根，请先完成知识确认")
                if current == "quality_review":
                    dev = state["stages"]["model_development"]["author"]
                    ensure(independent(dev, actor), "开发人员不能独立复核自己的实现")
                v = item["version"] + 1
                run = f"v{v:04d}-{uuid4().hex[:12]}"
                item = dict(status="RUNNING", version=v, run=run, author=actor.strip(),
                            inputs=artifacts.save(folder, inputs),
                            rules=artifacts.save(folder, rules[current]),
                            upstream={k: state["stages"][k]["run"] for k in self.order[:idx]})
                path = self._work(folder, current, item)
                path.mkdir()
                filename = Path(spec["template"]).name
                template = rules[current]["templates/" + spec["template"]].decode()
                content = template.replace("{{requirement_id}}", name).replace("{{version}}", f"v{v}")
                store.atomic(path / filename, content.encode())
                item["directory"] = path.relative_to(folder).as_posix()
                state["stages"][current] = item
                state["status"] = "RUNNING"
            elif action == "pause":
                ensure(status in {"RUNNING", "PENDING_APPROVAL", "WAITING_RESULT"}, "当前状态不能暂停")
                state.update(status="PAUSED", paused_from=status)
            elif action == "resume":
                ensure(status == "PAUSED", "当前需求未暂停")
                state["status"] = state.pop("paused_from")
            elif action == "fail":
                ensure(status in {"RUNNING", "WAITING_RESULT"} and note.strip(), "记录失败需要运行中任务和原因")
                item["partial"] = artifacts.save(folder, self._capture(self._work(folder, current, item), current, state))
                item.pop("citations", None)
                item.pop("result_binding", None)
                item["status"] = state["status"] = "FAILED"
            elif action == "rework":
                ensure(target in self.order[:idx+1] and state["stages"][target]["version"] > 0,
                       "只能退回已开始的阶段")
                ensure(note.strip() and actor.strip(), "返工需操作人和原因")
                self._invalidate(state, target)
                details["target"] = target
            elif action == "submit":
                ensure(status in {"RUNNING", "WAITING_RESULT"}, "当前状态不能提交")
                if state.get("ad_demo") and status == "RUNNING":
                    ensure(cite, "广告演练须声明实际引用")
                if cite is not None:
                    ensure(status == "RUNNING", "等待结果时不得替换验证计划引用")
                    options = artifacts.reference_options(state, spec, rules[current], keys)
                    citations = artifacts.cited(options, cite)
                    if state.get("ad_demo") and current != "requirement_analysis":
                        ensure({r["source"] for r in citations if r["scope"] == "example:ads"} ==
                               {r["source"] for r in options if r["scope"] == "example:ads"},
                               "广告演练须核对并引用本轮全部固定虚构材料")
                files = self._capture(self._work(folder, current, item), current, state)
                if state.get("ad_demo") and current == "data_validation":
                    from . import ad_validation
                    dev = state["stages"]["model_development"]
                    dev_files = self._capture(self._work(folder, "model_development", dev), "model_development", state)
                    ensure(artifacts.manifest(dev_files) == dev["files"], "已审开发交付发生变化")
                    ensure(status == "WAITING_RESULT" or "results.json" not in files,
                           "先冻结广告验证计划，不得提前附结果")
                    if status == "WAITING_RESULT":
                        self._verify_ad_snapshot(folder, item)
                        ensure(item["result_binding"] == ad_validation.binding(state, item, dev_files), "广告验证绑定不符")
                if self.demo_files is not None:
                    expected = self.demo_files[current]
                    if current == "data_validation" and status == "RUNNING":
                        expected = {"validation.md", "checks.sql", "assertions.json"}
                    ensure(files.keys() == expected, "演练交付清单不完整")
                if status == "WAITING_RESULT":
                    for key, expected in item["files"].items():
                        ensure(key in files and artifacts.digest(files[key]) == expected,
                               "验证计划已变更，请重新核对")
                template = rules[current]["templates/" + spec["template"]].decode()
                rendered = template.replace("{{requirement_id}}", name).replace("{{version}}", f"v{item['version']}")
                issues = artifacts.check_delivery(files, spec, rendered)
                if state.get("ad_demo") and current == "quality_review":
                    from .ad_review import check_issues
                    check_issues(files["issues.json"])
                try:
                    checks = check_stage(files, state, rules[current], vocabularies.get(current))
                except ValueError as exc:
                    raise WorkflowError(str(exc)) from exc
                if checks:
                    if checks["blocked"]:
                        self._commit(folder, state, "checks_rejected", checks=checks,
                                     files=artifacts.manifest(files), **details)
                        raise WorkflowError("静态检查阻断，刷新修订号后再提交 " +
                                            json.dumps(checks["issues"], ensure_ascii=False))
                    item["checks"] = checks
                if cite is not None:
                    item["citations"] = citations
                if current == "data_validation":
                    approval.assertions(files, state)
                    if "results.json" not in files:
                        ensure(status != "WAITING_RESULT", "仍在等待 results.json")
                        item["files"] = artifacts.save(folder, {k: files[k] for k in ("checks.sql", "assertions.json")})
                        if state.get("ad_demo"):
                            item["plan_report"] = artifacts.save(folder, {"validation.md": files["validation.md"]})
                            self._verify_ad_snapshot(folder, item)
                        item["result_binding"] = (ad_validation.binding(state, item, dev_files)
                                                  if state.get("ad_demo") else approval.binding(state, item))
                        item["status"] = state["status"] = "WAITING_RESULT"
                        self._commit(folder, state, "wait_for_result", checked_day=checked_day, **details)
                        return state
                    ensure(status == "WAITING_RESULT", "先提交校验计划，取得版本标识后再附 results.json")
                    try:
                        if state.get("ad_demo"):
                            ad_validation.check_receipts(files, state, item, rules[current])
                        approval.check_evidence(files, state, item)
                    except (ValueError, TypeError) as exc:
                        details["error"] = str(exc)
                        # 固定清单的离线演练须保留失败轮次的完整对账证据。
                        evidence = files if self.demo_files is not None else {"results.json": files["results.json"]}
                        details["invalid_result"] = artifacts.save(folder, evidence)
                        self._commit(folder, state, "result_rejected", **details)
                        raise
                item["files"] = artifacts.save(folder, files)
                item["open_issues"] = issues
                item["status"] = state["status"] = "PENDING_APPROVAL"
            elif action in ("approve", "reject"):
                ensure(status == "PENDING_APPROVAL", "当前没有待审批的交付")
                if action == "approve" and state.get("ad_demo"):
                    self._verify_ad_snapshot(folder, item)
                if action == "approve" and current != "requirement_analysis":
                    # 使用冻结交付和当前解析器重算，防止报告缺失或过期。
                    submitted = self._capture(self._work(folder, current, item), current, state)
                    ensure(artifacts.manifest(submitted) == item["files"], "交付文件已变更")
                    checked = check_stage(submitted, state, rules[current], vocabularies.get(current))
                    ensure(not checked["blocked"] and checked == item.get("checks"), "静态检查结果已变更")
                record = approval.decision(state, stage, version, actor, note)
                details["decision"] = record
                if action == "reject":
                    item.pop("citations", None)
                    item.pop("result_binding", None)
                    item["status"] = state["status"] = "REJECTED"
                else:
                    item.update(status="APPROVED", approval=record)
                    if idx == len(self.order) - 1:
                        state["status"] = "COMPLETED"
                    else:
                        next_stage = self.order[idx+1]
                        state.update(current_stage=next_stage, status=state["stages"][next_stage]["status"])
            elif action == "archive":
                ensure(status == "COMPLETED", "五阶段未全部通过")
                if state.get("ad_demo"):
                    # 结果报告可另行更新，归档仍须可追溯到原验证计划。
                    ensure(set(item.get("plan_report", {})) == {"validation.md"}, "广告验证初稿记录缺失")
                    self._verify_ad_snapshot(folder, item)
                for entry in state["stages"].values():
                    ensure(entry["status"] == "APPROVED" and entry["approval"]["files"] == entry["files"],
                           "存在未批准版本")
                    for group in ("files", "inputs", "rules"):
                        for key in entry[group].values():
                            blob = folder / "history/blobs" / key
                            ensure(not blob.is_symlink() and blob.is_file() and artifacts.digest(blob.read_bytes()) == key, "快照损坏或丢失")
                state["archive"] = {
                    "versions": {k: v["run"] for k, v in state["stages"].items()},
                    "open_issues": state["stages"]["quality_review"]["open_issues"],
                    "static_findings": [i for entry in state["stages"].values()
                                        for i in entry.get("checks", {}).get("issues", [])],
                }
                state["status"] = "ARCHIVED"
            else:
                raise WorkflowError(f"不支持此命令 {action}")
            self._commit(folder, state, action, checked_day=checked_day, **details)
            return state
