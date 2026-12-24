"""一个需求一个事件序列。每次命令重新核对前置版本。"""
import json
import re
import tempfile
from datetime import date
from pathlib import Path
from uuid import uuid4

from scripts.check_roles import catalog
from validators import artifact_checker
from . import approval, artifacts, state as store
from .state import WorkflowError, ensure

ROOT = Path(__file__).resolve().parents[1]
RESTARTABLE = {"CREATED", "REJECTED", "INVALIDATED", "FAILED"}
FROZEN = {"PENDING_APPROVAL", "APPROVED"}


class Workflow:
    def __init__(self, root=ROOT):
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

    def create(self, name, title, source, partition, *, dialect="spark", domain="", demo=False):
        folder = self.folder(name)
        ensure(title.strip() and dialect in ("spark", "hive"), "缺少标题或方言无效")
        ensure(date.fromisoformat(partition).isoformat() == partition, "日期格式应为 yyyy-MM-dd")
        ensure(demo == name.startswith("DEMO-") and (not demo or not domain),
               "演练必须使用 DEMO- 编号并与正式业务域隔离")
        with store.locked(self.base, name):
            ensure(not folder.exists(), "需求目录已存在，禁止覆盖")
            source = Path(source)
            ensure(source.is_file() and not source.is_symlink(), "请指定一个普通需求文件")
            data = source.read_bytes()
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
                state["initial_input"] = artifacts.save(draft, {source.name: data})
                store.commit(draft, state, "create")
                draft.rename(folder)
            return state

    def _work(self, folder, stage, item):
        parent = folder / self.specs[stage]["directory"]
        ensure(not parent.is_symlink() and parent.is_dir(), "阶段目录异常")
        path = parent / item["run"]
        ensure(path.parent == parent and not path.is_symlink(), "版本路径异常")
        return path

    def _invalidate(self, state, stage):
        start = self.order.index(stage)
        for key in self.order[start:]:
            item = state["stages"][key]
            if item["version"]:
                item["status"] = "INVALIDATED"
                item.pop("approval", None)
        state.update(current_stage=stage, status="INVALIDATED")
        state.pop("paused_from", None)

    def _drift(self, folder, state, inputs, rules):
        for stage in self.order:
            item = state["stages"][stage]
            if item["status"] in RESTARTABLE:
                break
            if item["inputs"] != artifacts.manifest(inputs):
                return stage, "原始输入已变更"
            if item["rules"] != artifacts.manifest(rules[stage]):
                return stage, "配置、知识或模板已变更"
            path = self._work(folder, stage, item)
            if not path.is_dir():
                return stage, "工作目录缺失"
            if item["status"] in FROZEN | {"WAITING_RESULT"}:
                current = artifacts.manifest(artifacts.capture(path))
                if item["status"] == "WAITING_RESULT":
                    current = {k: current.get(k) for k in ("checks.sql", "assertions.json")}
                if current != item["files"]:
                    return stage, "提交文件变更或缺失"
        return None

    def execute(self, name, action="status", *, stage="", version=None, actor="", note="",
                target="", revision=None):
        folder = self.folder(name)
        ensure(folder.is_dir(), "需求不存在")
        with store.locked(self.base, name):
            if action == "history":
                return [json.loads(p.read_bytes()) for p in store.records(folder)]
            state = store.load(folder)
            if state["status"] == "ARCHIVED":
                ensure(action == "status", "已归档，不能再流转")
                return state
            inputs = artifacts.capture(folder / "00_input") if (folder / "00_input").exists() else {}
            rules = artifacts.rules(self.root, state, self.specs.values())
            drift = self._drift(folder, state, inputs, rules)
            if drift:
                self._invalidate(state, drift[0])
                store.commit(folder, state, "invalidate", stage=drift[0], reason=drift[1])
                if action != "status":
                    raise WorkflowError(f"{drift[0]} {drift[1]}，关联审批已失效，请重新开始")
            if action == "status":
                return state
            if revision is not None:
                ensure(revision == state["revision"], "状态已更新，请刷新版本")
            current = state["current_stage"]
            if stage:
                ensure(stage == current, "不允许跳过当前阶段")
            idx = self.order.index(current)
            for key in self.order[:idx]:
                prior = state["stages"][key]
                ensure(prior["status"] == "APPROVED" and prior.get("approval"), "缺少上游审批")
            item = state["stages"][current]
            spec = self.specs[current]
            status = state["status"]
            details = dict(stage=current, actor=actor.strip(), note=note.strip())
            if action == "start":
                ensure(status in RESTARTABLE, "当前状态不能启动")
                ensure(inputs and all(b.strip() for b in inputs.values()), "输入缺失或为空")
                ensure(actor.strip(), "请记录执行者")
                if not state["demo"] and current == "model_development":
                    ensure(artifact_checker.read_roots(rules[current]),
                           "正式开发缺少适用的已生效企业词根，请先完成知识确认")
                if current == "quality_review":
                    dev = state["stages"]["model_development"]["author"]
                    ensure(actor.strip().casefold() != dev.casefold(), "开发人员不能独立复核自己的实现")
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
                item["partial"] = artifacts.save(folder, artifacts.capture(self._work(folder, current, item)))
                item["status"] = state["status"] = "FAILED"
            elif action == "rework":
                ensure(target in self.order[:idx+1] and state["stages"][target]["version"] > 0,
                       "只能退回已开始的阶段")
                ensure(note.strip() and actor.strip(), "返工需操作人和原因")
                self._invalidate(state, target)
                details["target"] = target
            elif action == "submit":
                ensure(status in {"RUNNING", "WAITING_RESULT"}, "当前状态不能提交")
                files = artifacts.capture(self._work(folder, current, item))
                if status == "WAITING_RESULT":
                    for key, expected in item["files"].items():
                        ensure(key in files and artifacts.digest(files[key]) == expected,
                               "验证计划已变更，请重新核对")
                template = rules[current]["templates/" + spec["template"]].decode()
                rendered = template.replace("{{requirement_id}}", name).replace("{{version}}", f"v{item['version']}")
                issues = artifacts.check_delivery(files, spec, rendered)
                try:
                    checks = artifact_checker.run(files, state, rules[current])
                except ValueError as exc:
                    raise WorkflowError(str(exc)) from exc
                if checks:
                    if checks["blocked"]:
                        store.commit(folder, state, "checks_rejected", checks=checks,
                                     files=artifacts.manifest(files), **details)
                        raise WorkflowError("静态检查阻断，刷新修订号后再提交 " +
                                            json.dumps(checks["issues"], ensure_ascii=False))
                    item["checks"] = checks
                if current == "data_validation":
                    approval.assertions(files, state)
                    if "results.json" not in files:
                        ensure(status != "WAITING_RESULT", "仍在等待 results.json")
                        item["files"] = artifacts.save(folder, {k: files[k] for k in ("checks.sql", "assertions.json")})
                        item["result_binding"] = approval.binding(state, item)
                        item["status"] = state["status"] = "WAITING_RESULT"
                        store.commit(folder, state, "wait_for_result", **details)
                        return state
                    ensure(status == "WAITING_RESULT", "先提交校验计划，取得版本标识后再附 results.json")
                    try:
                        approval.check_evidence(files, state, item)
                    except (ValueError, TypeError) as exc:
                        details["error"] = str(exc)
                        details["invalid_result"] = artifacts.save(folder, {"results.json": files["results.json"]})
                        store.commit(folder, state, "result_rejected", **details)
                        raise
                item["files"] = artifacts.save(folder, files)
                item["open_issues"] = issues
                item["status"] = state["status"] = "PENDING_APPROVAL"
            elif action in ("approve", "reject"):
                ensure(status == "PENDING_APPROVAL", "当前没有待审批的交付")
                if action == "approve" and current != "requirement_analysis":
                    # 使用冻结交付和当前解析器重算，防止报告缺失或过期。
                    submitted = artifacts.capture(self._work(folder, current, item))
                    ensure(artifacts.manifest(submitted) == item["files"], "交付文件已变更")
                    checked = artifact_checker.run(submitted, state, rules[current])
                    ensure(not checked["blocked"] and checked == item.get("checks"), "静态检查结果已变更")
                record = approval.decision(state, stage, version, actor, note)
                details["decision"] = record
                if action == "reject":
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
                    "at": store.now(),
                }
                state["status"] = "ARCHIVED"
            else:
                raise WorkflowError(f"不支持此命令 {action}")
            store.commit(folder, state, action, **details)
            return state
