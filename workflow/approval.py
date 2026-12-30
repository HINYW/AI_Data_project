"""人工审批及离线验收证据的结构检查。"""
from datetime import datetime
from decimal import Decimal
from .state import ensure, now


def decision(state, stage, version, actor, note):
    ensure(stage == state["current_stage"], "只能审核当前阶段")
    item = state["stages"][stage]
    ensure(item["status"] == "PENDING_APPROVAL" and item["version"] == version,
           "待审版本不符，请核对阶段与版本")
    ensure(actor.strip() and note.strip(), "审批人和意见不能为空")
    return {"stage": stage, "version": version, "actor": actor.strip(), "note": note.strip(),
            "at": now(), "run": item["run"], "files": item["files"], "demo": state["demo"]}


def assertions(files, state):
    from validators.contracts import document
    obj = document(files["assertions.json"])
    ensure(isinstance(obj, dict) and obj, "断言应为非空编号到检查定义的映射")
    expected = {}
    for key, spec in obj.items():
        ensure(key.strip() and isinstance(spec, dict) and "expected" in spec, f"缺少断言定义 {key}")
        for field in ("purpose", "basis"):
            ensure(isinstance(spec.get(field), str) and spec[field].strip(), f"断言缺少 {field}")
        ensure(spec.get("script") == "checks.sql" and spec.get("engine") == state["dialect"]
               and spec.get("partition") == state["partition"], f"断言目标不符 {key}")
        ensure(spec.get("compare") == "eq" and type(spec.get("tolerance")) in (int, Decimal)
               and spec["tolerance"] == 0,
               "V1 仅支持精确相等且容差为零的断言")
        value = spec["expected"]
        ensure(not isinstance(value, (dict, list))
               and (not isinstance(value, Decimal) or value.is_finite()), "断言需要标量预期值")
        expected[key] = value
    return expected


def binding(state, item):
    return {"id": state["id"], "run": item["run"], "engine": state["dialect"],
            "partition": state["partition"], "demo": state["demo"],
            "checks_sha256": item["files"]["checks.sql"],
            "assertions_sha256": item["files"]["assertions.json"]}


def check_evidence(files, state, item):
    expected = assertions(files, state)
    from validators.contracts import document
    try:
        result = document(files["results.json"])
    except (ValueError, RecursionError):
        raise ValueError("结果含重复键、非法数值或无效 JSON") from None
    ensure(isinstance(result, dict), "验证结果需要对象")
    for key, value in binding(state, item).items():
        ensure(result.get(key) == value and type(result.get(key)) is type(value), f"执行依据不匹配 {key}")
    for key in ("source", "executed_at", "engine_version"):
        ensure(isinstance(result.get(key), str) and result[key].strip(), f"缺少执行证据 {key}")
    ensure(datetime.fromisoformat(result["executed_at"]).tzinfo is not None, "执行时间需带时区")
    actual = result.get("actual")
    ensure(isinstance(actual, dict) and actual.keys() == expected.keys(), "断言编号缺失或多余")
    for key, value in expected.items():
        ensure(type(actual[key]) is type(value) and actual[key] == value, f"断言未通过 {key}")
