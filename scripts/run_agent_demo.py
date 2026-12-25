"""DEMO-AGENT-001 v1 专用。只在内存计算，SQL 文件仅解析列名。"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import sys

import sqlglot

from scripts import order_replay

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "agent_order"
PLAN = EXAMPLE / "05_validation"
INPUT = ROOT / "examples" / "order_payment" / "input.json"
PINS = {
    INPUT: "ce646b1a8b1fd15b24dddd4ec0b4c4e218512d6dd01c852928b5f589637fbc68",
    PLAN / "checks.sql": "bf1e5a0812d72eab8c2153666c1443db914f83d2ff61aa814976d7eb299b49f3",
    PLAN / "assertions.json": "cd571a31ed8b100739cc223e4daf048323064094c1a0f4b7b12d5fcfabdf21ac",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def present(*fields):
    return all(isinstance(x, str) and x.strip(" ") for x in fields)


def source(data):
    """Q01、Q02。先保留每个上报版本，再独立判断冲突。"""
    day = data["dt"]
    orders = data["ods_order_info"]
    owner = {r["order_id"]: r["user_id"] for r in orders}
    today = [r for r in orders if r["order_dt"] == day]
    checks = dict(
        src_order_rows=len(orders),
        src_order_key_errors=len(orders) - len(owner.keys() - {None}),
        src_order_missing=sum(not present(r["order_id"], r["user_id"], r["order_dt"]) for r in orders),
        src_orders=len({r["order_id"] for r in today}),
        src_order_users=len({r["user_id"] for r in today}),
    )
    rows = data["ods_payment_info"]
    fields = ("payment_id", "order_id", "pay_dt", "status", "amount_cents")
    variants = Counter(tuple(r[f] for f in fields) for r in rows)
    versions = Counter(k[0] for k in variants)
    checks.update(
        src_reports=len(rows),
        src_repeats=sum(n - 1 for n in variants.values()),
        src_conflicts=sum(n > 1 for k,n in versions.items() if k is not None),
        src_payment_missing=sum(n for (pid,oid,dt,status,c),n in variants.items()
                                if not present(pid,oid,dt,status) or c is None),
        src_other_status=sum(s not in (None, "success", "failed") for _,_,_,s,_ in variants),
        src_orphans=sum(dt == day and s == "success" and owner.get(oid) is None
                        for _,oid,dt,s,_ in variants),
    )
    return checks, variants, owner


def reference(data, layers):
    day = data["dt"]
    q, variants, owner = source(data)
    # Q03 对账金额直接从事件取值，用户归属仅供明细和用户比对。
    paid = [(pid, oid, cents) for pid,oid,dt,status,cents in variants
            if dt == day and status == "success"]
    q.update(src_paid_events=len(paid), src_pay_cents=sum(c for _,_,c in paid))
    events = Counter((pid, owner[oid], day, c) for pid,oid,c in paid)
    dwd, dws, ads = ([r for r in layers[name] if r["dt"] == day]
                     for name in ("dwd","dws","ads"))
    # Q04、Q05 比较含出现次数的完整事件。
    details = Counter((r["payment_id"],r["user_id"],r["pay_dt"],r["amount_cents"]) for r in dwd)
    q.update(
        dwd_rows=len(dwd),
        dwd_key_errors=len(dwd) - len({k[0] for k in details} - {None}),
        dwd_invalid=sum(n for (pid,u,dt,c),n in details.items()
                        if not present(pid,u) or dt != day or c is None),
        dwd_pay_users=len({k[1] for k in details} - {None}),
        dwd_cents=sum(r["amount_cents"] for r in dwd if r["amount_cents"] is not None),
        dwd_event_diffs=sum(details[k] != events[k] for k in details.keys() | events.keys()),
    )
    # Q06、Q07 从源数据按集合重建用户日，目标重复不能放大源端人数。
    placed = Counter(r["user_id"] for r in data["ods_order_info"] if r["order_dt"] == day)
    payers = {owner[o] for _,o,_ in paid}
    users = placed.keys() | payers
    expected_rows = {(u, placed[u], int(u in payers), sum(c for _,o,c in paid if owner[o] == u))
                     for u in users}
    grouped = Counter((r["user_id"],r["order_count"],r["has_pay"],r["pay_cents"]) for r in dws)
    missing = users - {t[0] for t in grouped}
    q.update(
        dws_rows=len(dws),
        dws_key_errors=len(dws) - len({t[0] for t in grouped} - {None}),
        dws_invalid=sum(n for (u,o,h,c),n in grouped.items()
                        if not (present(u) and o is not None and o >= 0 and h in (0,1)
                                and c is not None and (h == 1 or (o > 0 and c == 0)))),
        dws_orders=sum(r["order_count"] or 0 for r in dws),
        dws_order_users=sum((r["order_count"] or 0) > 0 for r in dws),
        dws_pay_users=sum(r["has_pay"] == 1 for r in dws),
        dws_intersection=sum((r["order_count"] or 0) > 0 and r["has_pay"] == 1 for r in dws),
        dws_cents=sum(r["pay_cents"] or 0 for r in dws),
        src_pay_users=len(payers), src_intersection=len(placed.keys() & payers),
        dws_user_diffs=len(missing) + sum(n - int(t in expected_rows) for t,n in grouped.items()),
    )
    # Q08 仅取固定样例的全站日分区。
    def valid(r):
        o,u,p,c,x = (r[k] for k in ("order_count","order_users","pay_users","pay_cents","conversion_pct"))
        return (None not in (o,u,p,c) and o >= u >= 0 and p >= 0 and
                ((u == 0 and x is None) or (u > 0 and x is not None and 0 <= Decimal(x) <= 100)))
    q.update(ads_rows=len(ads), ads_invalid=sum(not valid(r) for r in ads))
    for k in ("order_count","order_users","pay_users","pay_cents","conversion_pct"):
        q[k] = max((r[k] for r in ads if r[k] is not None), default=None)
    # Q09 只取次日源活动，不使用目标表。
    tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    dates = {r["order_id"]: r["order_dt"] for r in data["ods_order_info"]}
    buyers = {owner[o] for o,dt in dates.items() if dt == tomorrow}
    history = {owner[o] for _,o,dt,s,_ in variants
               if dt == tomorrow and s == "success" and o in dates and dates[o] < dt}
    pct = (Decimal(100 * len(buyers & history)) / len(buyers)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP) if buyers else None
    q.update(next_order_users=len(buyers), next_history_payers=len(history),
             next_reference_pct=None if pct is None else str(pct))
    return q


def scenarios(data, layers):
    """仅改变深拷贝。异常样例必须被检出，正常边界必须满足口径。"""
    cases = []
    def test(label, observed, wanted):
        cases.append(dict(case=label, observed=observed, wanted=wanted,
                          ok=json.dumps(observed) == json.dumps(wanted)))

    def subset(q, *keys):
        return [q[k] for k in keys]

    raw = order_replay.materialize(data, deduplicate=False)
    test("故意保留重复上报，检查重复键、事件差异、毛额（分）",
         subset(reference(data, raw), "dwd_key_errors", "dwd_event_diffs", "pay_cents"), [1,1,21000])
    bad = deepcopy(layers)
    bad["dwd"][0]["amount_cents"] += 100
    bad["dwd"][1]["amount_cents"] -= 100
    test("两笔金额各错一元且方向相反，检查总额（分）与差异组合",
         subset(reference(data, bad), "dwd_cents","dwd_event_diffs"), [15000,4])
    bad = deepcopy(layers)
    bad["dws"].append(dict(bad["dws"][0]))
    test("重复 U1 用户日，检查源支付人数、重复键与差异行",
         subset(reference(data,bad), "src_pay_users","dws_key_errors","dws_user_diffs"), [2,1,1])
    bad = deepcopy(layers)
    bad["dws"][0]["has_pay"] = 2
    test("非法支付标记，检查异常行和用户日差异",
         subset(reference(data,bad), "dws_invalid","dws_user_diffs"), [1,1])
    for label,change,key in [
        ("同号跨日异状态，先检冲突", {"pay_dt":"2026-01-16", "status":"failed"}, "src_conflicts"),
        ("当日成功支付缺少订单归属", {"order_id":"unknown"}, "src_orphans"),
        ("支付金额缺失", {"amount_cents":None}, "src_payment_missing"),
    ]:
        bad = deepcopy(data)
        rows = bad["ods_payment_info"]
        if key == "src_conflicts":
            rows.append(dict(rows[0], **change))
        else:
            rows[0].update(change)
        test(label, source(bad)[0][key], 1)
    extra = deepcopy(data)
    rows = extra["ods_payment_info"]
    rows.append(dict(rows[0], payment_id="P6"))
    test("新增同额不同号支付，检查毛额（分）", order_replay.materialize(extra)["ads"][0]["pay_cents"],19000)
    for day, wanted in [("2026-01-16",[0,0,1,2000,None]), ("2026-01-17",[0,0,0,0,None])]:
        summary = order_replay.materialize(dict(data,dt=day))["ads"][0]
        test(day+" 独立内存推演，按单量、下单人数、支付人数、金额（分）、转化率排列",
             subset(summary,"order_count","order_users","pay_users","pay_cents","conversion_pct"),wanted)
    empty = order_replay.materialize(dict(data,ods_payment_info=[]))
    test("有下单无支付，检查转化率（%）",empty["ads"][0]["conversion_pct"],"0.00")
    replayed = order_replay.materialize(data)
    test("同样输入再次计算，三层内容一致",
         all(replayed[k] == layers[k] for k in ("dwd","dws","ads")),True)
    return cases


def simulate():
    """检查固定样例的输入和方案，返回仅读取本地文件的模拟证据。"""
    for path, sha in PINS.items():
        if digest(path) != sha:
            raise ValueError(f"输入或方案已变更，需重新核对 {path.name}")
    data = json.loads(INPUT.read_bytes())
    layers = order_replay.materialize(deepcopy(data))
    measured = reference(data, layers)
    cases = scenarios(data, layers)
    # 先完成独立计算，最后读取断言作比较。SQL 仅用于静态核对列别名。
    specs = json.loads((PLAN/"assertions.json").read_bytes())
    statements = sqlglot.parse((PLAN/"checks.sql").read_text(encoding="utf-8"),read="spark")
    names = [(f"Q{i:02d}", col.output_name) for i,st in enumerate(statements,1) for col in st.expressions]
    if names != [(v["query"], k) for k,v in specs.items()] or specs.keys() != measured.keys():
        raise ValueError("查询输出、断言与模拟值未一一对应")
    comparisons = []
    for key,spec in specs.items():
        if (spec["compare"], spec["tolerance"],spec["partition"],spec["engine"]) != ("eq",0,data["dt"],"spark"):
            raise ValueError(key)
        value, expected = measured[key],spec["expected"]
        comparisons.append(dict(query=spec["query"], key=key, purpose=spec["purpose"],
                                expected=expected, simulated=value,
                                ok=type(value) is type(expected) and value == expected))
    evidence = dict(mode="python_offline_simulation", sql_executed=False, database_connected=False,
                    example="DEMO-AGENT-001", version="1.1.0", partition=data["dt"],
                    simulated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    python=sys.version.split()[0], sqlglot=sqlglot.__version__,
                    sha256={p.relative_to(ROOT).as_posix():digest(p)
                            for p in [*PINS,Path(__file__).resolve(),Path(order_replay.__file__)]},
                    comparisons=comparisons, scenarios=cases)
    return evidence


def report(evidence):
    comparisons = evidence["comparisons"]
    cases = evidence["scenarios"]
    count = sum(r["ok"] for r in comparisons)
    passed = sum(r["ok"] for r in cases)
    result = f"方案断言 {count}/{len(comparisons)} 项相符，补充场景 {passed}/{len(cases)} 项符合预期。"
    def show(x):
        return json.dumps(x,ensure_ascii=False)
    lines = [
        "# DEMO-AGENT-001 · 数据验证 v1 离线模拟", "",
        "**"+result+"** 仅使用本地 Python 内存计算。未连接数据库，未执行 SQL。", "",
        "业务日为 "+evidence["partition"]+"。原需求仍需对应批次的 Spark 实测证据及最终审核。", "",
        "## 模拟对账", "",
        "使用项目 scripts/order_replay.py 从虚构订单 examples/order_payment/input.json 构造支付明细、用户日和全站日。"
        "复算工具另查样例用户清单，此处只用三层输出。独立从订单和流水重建对账基准，按事件内容和出现次数、用户日及全站指标比较。"
        "完成计算后才对照 examples/agent_order/05_validation/assertions.json，要求 JSON 类型和值均一致，容差为零。", "",
        "| 组别 | 断言 | 检查内容 | 预期 | 模拟 | 结果 |",
        "|---|---|---|---:|---:|---|"]
    for row in comparisons:
        verdict = "相符" if row["ok"] else "差异"
        lines.append(f'| {row["query"]} | `{row["key"]}` | {row["purpose"]} | {show(row["expected"])} | {show(row["simulated"])} | {verdict} |')
    lines.extend(["","## 补充场景","","下列场景使用独立副本或临时内存结果，未变更原始文件或目标分区。异常场景以检出预设偏差为成功。","","| 场景 | 预期 | 模拟 | 结果 |","|---|---|---|---|"])
    for case in cases:
        verdict = "符合" if case["ok"] else "差异"
        lines.append(f'| {case["case"]} | {show(case["wanted"])} | {show(case["observed"])} | {verdict} |')
    lines.extend(["","## 复现与限制","",
        "在项目虚拟环境中从仓库根目录运行 `python -m scripts.run_agent_demo`。"
        "同目录 simulation.json 含时间、版本及文件摘要。","",
        "只解析校验 SQL 的输出列。SQL 实际语义、Spark 兼容性、分区覆盖与恢复、历史波动和调度控制仍待核实。"
        "全量读取成本与调度保障两项提醒仍开放。模拟记录不能作为 results.json 提交。",""])
    return result, "\n".join(lines), count == len(comparisons) and passed == len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="导出到新的本地目录")
    args = parser.parse_args()
    try:
        evidence = simulate()
        summary, markdown, ok = report(evidence)
        if args.export:
            args.export.mkdir(parents=True, exist_ok=False)
            (args.export / "simulation.json").write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (args.export / "report.md").write_text(markdown, encoding="utf-8")
    except FileExistsError:
        parser.error("导出目录已存在，请指定新目录，原文件未覆盖")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    print(summary, "仅 Python 内存复算，未运行 SQL 或更新审批。")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
