"""V1.2 第五阶段虚构广告样例。只读固定清单，内存计算，无工作流副作用。"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
import json

from scripts.enterprise_guard import AD_DIR, ROOT, read_ad_file, require


MILLION = 1_000_000
DELIVERY = {"batch", "seq", "arrived"}


def fixture(name):
    return json.loads(read_ad_file(ROOT, f"{AD_DIR}/{name}.json"))


def instant(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def key(row, fields):
    return tuple(row[field] for field in fields)


def deliveries_by_key(rows, cutoff, *, exclusive):
    """共同核对七源字段与投递坐标，按业务键保留所有候选。"""
    limit = instant(cutoff)
    specs = fixture("sources")["tables"]
    require({"ods_ad_" + name for name in rows} == specs.keys(), "来源集合")
    facts = {}
    for name, deliveries in rows.items():
        spec = specs["ods_ad_" + name]
        columns = spec["columns"][:-1]
        seen, candidates = set(), defaultdict(list)
        for row in deliveries:
            stamp = row.get("arrived")
            require(isinstance(stamp, str) and instant(stamp).isoformat() + "Z" == stamp,
                    name + " 到达时刻")
            if instant(stamp) > limit or (exclusive and instant(stamp) == limit):
                continue
            require(row.keys() == {c["name"] for c in columns}, name + " 字段")
            for column in columns:
                val = row[column["name"]]
                if val is None and column["nullable"]:
                    continue
                if column["type"] == "BIGINT":
                    valid = type(val) is int and 0 <= val < 2**63
                else:
                    valid = isinstance(val, str) and val.strip() == val and bool(val)
                require(valid, name + " 字段值")
                if column["type"] == "TIMESTAMP":
                    require(instant(val).isoformat() + "Z" == val, name + " 时间格式")
            position = key(row, spec["key"])
            require(position not in seen, name + " 投递坐标冲突")
            seen.add(position)
            require(row.get("event_time", row["arrived"]) <= row["arrived"], name + " 未来事件")
            candidates[key(row, spec["identity"])].append(row)
        facts[name] = dict(candidates)
    return facts


def normalize(rows, cutoff):
    """第五阶段原规则使用含截止的样例，异值直接报错。"""
    facts, retries = {}, Counter()
    for name, groups in deliveries_by_key(rows, cutoff, exclusive=False).items():
        unique = {}
        for identity, candidates in groups.items():
            for row in candidates:
                content = {k: v for k, v in row.items() if k not in DELIVERY}
                if identity in unique:
                    require(unique[identity] == content, name + " 同键异值")
                    retries[name] += 1
                unique[identity] = content
        facts[name] = unique
    return facts, retries


def histories(facts):
    versions = defaultdict(list)
    for table in ("campaign", "creative"):
        for (account, obj, start), row in sorted(facts[table].items()):
            chain = versions[table, account, obj]
            require(start < row["valid_to"], table + " 空区间")
            require(not chain or chain[-1]["valid_to"] <= start, table + " 历史重叠")
            chain.append(row)
    return versions


def as_of(chain, when):
    return next((r for r in chain if r["valid_from"] <= when < r["valid_to"]), None)


def snapshots(versions, cutoff):
    """仅展开本例已结束的 UTC 日，日内历史仍独立匹配。"""
    result = {}
    for identity, chain in versions.items():
        for row in chain:
            day = instant(row["valid_from"]).date()
            while True:
                end = day.isoformat() + "T23:59:59Z"
                if end > cutoff or end >= row["valid_to"]:
                    break
                result[(day.isoformat(), *identity)] = row
                day += timedelta(days=1)
    return result


def flow(facts, versions):
    groups, valid_clicks, issues = defaultdict(Counter), {}, Counter()
    for table in ("impression", "click"):
        for (account, event), row in facts[table].items():
            moment, plan, asset = key(row, ("event_time", "plan_id", "asset_id"))
            require(row["quality_version"] == "q1" and row["quality"] in
                    ("valid", "invalid", "unknown"), table + " 质量版本或状态")
            if table == "click" and (account, row["imp_id"]) not in facts["impression"]:
                issues["orphan"] += 1
            if not (as_of(versions["campaign", account, plan], moment)
                    and as_of(versions["creative", account, asset], moment)):
                issues["missing_history"] += 1
                continue
            group = (moment[:10], account, plan, asset, row["media_id"], row["placement_id"])
            if row["quality"] == "unknown":
                issues["unknown_quality"] += 1
            elif row["quality"] == "invalid":
                groups[group]["invalid_" + table + "_count"] += 1
            else:
                groups[group][table + "_count"] += 1
                if table == "click":
                    valid_clicks[account, event] = (moment, group)
    return groups, valid_clicks, issues


def allocate(facts, clicks, groups, rule):
    latest, shares, assigned = {}, Counter(), {}
    for (account, event, revision), row in facts["conversion"].items():
        pair = account, event
        if pair not in latest or revision > latest[pair]["revision"]:
            latest[pair] = row
    for (account, event, revision, version, touch), row in facts["attribution"].items():
        if version != rule:
            continue
        pair = account, event
        require((account, event, revision) in facts["conversion"], "归因缺少转化修订")
        if revision != latest[pair]["revision"]:
            continue
        require((account, touch) in clicks, "归因缺有效点击")
        when, group = clicks[account, touch]
        lag = instant(latest[pair]["event_time"]) - instant(when)
        require(timedelta(0) <= lag <= timedelta(hours=48), "归因窗口")
        portion = row["weight_ppm"]
        require(0 < portion <= MILLION, "权重越界")
        shares[pair] += portion
        groups[group]["weight_ppm"] += portion
        assigned[account, event, revision, version, touch] = (group, portion)
    require(all(total == MILLION for total in shares.values()), "归因不守恒")
    return latest, assigned, len(latest) - len(shares)


def ledger(records):
    daily, adjusted = defaultdict(Counter), Counter()
    for (account, action_id), row in records.items():
        kind, amount, currency, moment, ref = key(
            row, ("action", "debit_micros", "currency_code", "event_time", "original"))
        require(row["unit"] == "micros" and amount > 0, "资金单位或绝对量")
        require(kind in {"charge", "refund", "reversal", "hold", "release"}, "未知资金动作")
        if kind in {"refund", "reversal"}:
            parent = records.get((account, ref))
            require(parent and parent["action"] == "charge", "调整缺原扣费")
            require(parent["currency_code"] == currency and parent["event_time"] <= moment,
                    "原单币种或时间")
            adjusted[account, ref] += amount
            require(adjusted[account, ref] <= parent["debit_micros"], "超额调整")
        else:
            require(ref is None, "意外原单引用")
        group = daily[moment[:10], account, currency]
        group[kind + "_count"] += 1
        group[kind + "_micros"] += amount
        if kind not in {"hold", "release"}:
            group["spend_micros"] += amount if kind == "charge" else -amount
    return dict(daily)


def ratio(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def rollup(rows):
    amounts = Counter()
    for row in rows:
        amounts.update(row)
    clicks = amounts["click_count"]
    return (amounts, ratio(clicks, amounts["impression_count"]),
            ratio(amounts["weight_ppm"], MILLION * clicks))


def replay(rows, cutoff, rule="r1"):
    require(rule in {"r1", "r2"}, "未知样例规则")
    facts, retries = normalize(rows, cutoff)
    versions = histories(facts)
    groups, clicks, issues = flow(facts, versions)
    latest, assigned, unassigned = allocate(facts, clicks, groups, rule)
    effects = defaultdict(Counter)
    for group, counts in groups.items():
        effects[group[:4]].update(counts)
    undefined = {}
    for group, counts in effects.items():
        for name, denominator in (("ctr", "impression_count"), ("cvr", "click_count")):
            if not counts[denominator]:
                undefined[group, name] = denominator + " 为零"
    return dict(cutoff=cutoff, rule=rule, versions=dict(versions), retries=retries,
                snapshots=snapshots(versions, cutoff), facts=facts, undefined=undefined,
                groups=dict(groups), effects=dict(effects), conversions=latest, assigned=assigned,
                unattributed=unassigned, issues=issues, daily=ledger(facts["billing"]))


def changes(old, new):
    """逐层列出实际变化和需要重核的日期。即使总量相同也核对动作与维度版本。"""
    result = defaultdict(set)
    for section in ("impression", "click", "billing"):
        left, right = old["facts"][section], new["facts"][section]
        for k in left.keys() | right.keys():
            if left.get(k) != right.get(k):
                for side in (left, right):
                    if k in side:
                        day = side[k]["event_time"][:10]
                        result[section].add(day)
                        if section == "billing":
                            result["daily"].add(day)
                        else:
                            result["groups"].add(day)
                            result["effects"].add(day)
    for state in (old, new):
        for section in ("impression", "click"):
            for row in state["facts"][section].values():
                moment = row["event_time"]
                for dim, field in (("campaign", "plan_id"), ("creative", "asset_id")):
                    identity = dim, row["account_id"], row[field]
                    if as_of(old["versions"].get(identity, ()), moment) != as_of(
                            new["versions"].get(identity, ()), moment):
                        for affected in (section, "groups", "effects"):
                            result[affected].add(moment[:10])
    for section in ("snapshots", "groups", "effects", "daily", "conversions", "assigned"):
        left, right = old[section], new[section]
        for k in left.keys() | right.keys():
            if left.get(k) == right.get(k):
                continue
            for state in (old, new):
                if k not in state[section]:
                    continue
                if section == "conversions":
                    result[section].add(state[section][k]["event_time"][:10])
                elif section == "assigned":
                    result[section].add(state[section][k][0][0])
                    result["groups"].add(state[section][k][0][0])
                    result["effects"].add(state[section][k][0][0])
                    result["conversions"].add(state["conversions"][k[:2]]["event_time"][:10])
                else:
                    result[section].add(k[0])
    return dict(result)


def summary(state):
    """仅在固定样例的完整键集上做手算对照，绝不跨币种、账户或日期错配。"""
    day = "2026-01-01"
    keys = [(f"2026-01-0{d}", "A", "CNY") for d in range(1, 4)]
    require(set(state["daily"]) == set(keys), "账务键集")
    require(set(state["effects"]) == {(day, "A", "P", "X")}, "效果键集")
    require(set(state["conversions"]) == {("A", "V")} and
            state["conversions"]["A", "V"]["event_time"][:10] == keys[1][0], "转化键或日期")
    totals, ctr, cvr = rollup(state["effects"].values())
    plan = state["snapshots"].get((day, "campaign", "A", "P"))
    require(plan and plan["currency_code"] == "CNY", "预算版本")
    values = {name: totals[name] for name in
              ("impression_count", "click_count", "invalid_click_count", "weight_ppm")}
    values.update(conversion_count=len(state["conversions"]), unattributed=state["unattributed"],
                  ctr=str(ctr), cvr=str(cvr), budget_micros=plan["budget_micros"],
                  retry_count=sum(state["retries"].values()), orphan=state["issues"]["orphan"],
                  unknown=state["issues"]["missing_history"] + state["issues"]["unknown_quality"])
    for name in ("charge", "refund", "reversal", "spend"):
        field = name + "_micros"
        values[field] = sum(row[field] for row in state["daily"].values())
    for number, k in enumerate(keys, 1):
        values[f"day{number}"] = state["daily"][k]["spend_micros"]
    return values


def reconcile(actual, expected):
    require(actual.keys() == expected.keys(), "断言键集")
    for name, value in expected.items():
        require(type(actual[name]) is type(value) and actual[name] == value, "差异 " + name)


def main():
    try:
        baseline = fixture("expected")
        state = replay(fixture("input")["rows"], baseline["cutoff"])
        actual = summary(state)
        reconcile(actual, baseline["checks"])
    except (OSError, ValueError, KeyError, TypeError):
        print("广告样例复算阻断，请检查固定版本、输入契约和断言。")
        return 1
    print(f"虚构广告样例 {len(actual)}/{len(actual)} 项一致。仅 Python 内存复算，未执行 SQL。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
