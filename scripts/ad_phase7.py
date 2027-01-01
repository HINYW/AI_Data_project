"""第七阶段专用离线参考。对原始投递复算，绝不写回执行证据。"""
from collections import Counter, defaultdict
from datetime import timedelta

from scripts.ad_replay import DELIVERY, MILLION, deliveries_by_key, fixture, instant, key
from scripts.enterprise_guard import require

DAY = timedelta(days=1)
SOURCES = {
    "impression_count": ("impression",),
    "click_count": ("click",), "invalid_click_count": ("click",),
    "weight_ppm": ("click", "conversion", "attribution"),
    "conversion_count": ("conversion",), "budget_micros": ("campaign",),
    "charge_micros": ("billing",), "refund_micros": ("billing",), "reversal_micros": ("billing",),
}
MEASURES = {
    "performance": ("impression_count", "click_count", "invalid_click_count", "weight_ppm"),
    "conversion": ("conversion_count",), "budget": ("budget_micros",),
    "billing": ("charge_micros", "refund_micros", "reversal_micros"),
}


def collapse(rows, cutoff):
    grouped = deliveries_by_key(rows, cutoff, exclusive=True)
    unique, conflicts = {}, {}
    retries = 0
    for name, groups in grouped.items():
        unique[name], conflicts[name] = {}, {}
        for identity, candidates in groups.items():
            payloads = {}
            for row in sorted(candidates, key=lambda r: r["arrived"]):
                payload = frozenset((k, v) for k, v in row.items() if k not in DELIVERY)
                payloads.setdefault(payload, row)
            retries += len(candidates) - len(payloads)
            if len(payloads) == 1:
                unique[name][identity] = next(iter(payloads.values()))
            else:
                conflicts[name][identity] = list(payloads.values())
    return unique, conflicts, retries


def effect_key(row):
    return (row["event_time"][:10], *key(row, ("account_id", "plan_id", "asset_id")))


def attribution(action, parts, clicks):
    if not parts:
        return "unattributed"
    if any(r["weight_ppm"] <= 0 for r in parts) or sum(r["weight_ppm"] for r in parts) != MILLION:
        return "weight_mismatch"
    ready = instant(action["arrived"])
    deadlines = []
    for share in parts:
        touch = clicks.get((action["account_id"], share["touch_no"]))
        if not touch or (touch["quality_version"], touch["quality"]) != ("q1", "valid"):
            return "ineligible_touch"
        moment = instant(touch["event_time"])
        if not moment <= instant(action["event_time"]) < moment + DAY:
            return "outside_window"
        ready = max(ready, instant(touch["arrived"]), instant(share["arrived"]))
        deadlines.append(moment + 2 * DAY)
    return "ok" if ready < min(deadlines) else "authorization_required"


def ledger(records, conflicts):
    """先分离不可比项。可疑同链动作只传待核，不贡献数值。"""
    daily, blocked, status, remaining = defaultdict(Counter), {}, {}, {}
    chains = defaultdict(lambda: defaultdict(list))

    def mark(r, reason):
        field = r["action"] + "_micros"
        grain = (r["event_time"][:10], r["account_id"], r["currency_code"])
        status[r["account_id"], r["charge_no"]] = reason
        if reason == "ok":
            daily[grain][field] += r["debit_micros"]
        elif field in MEASURES["billing"]:
            blocked["billing", grain, field] = reason
        else:
            for component in MEASURES["billing"]:
                blocked["billing", grain, component] = reason

    for ident, rows in conflicts.items():
        for r in rows:
            mark(r, "conflict")
    for ident, r in records.items():
        if r["action"] == "charge":
            if r["unit"] == "micros" and r["debit_micros"] > 0:
                remaining[ident] = r["debit_micros"]
                mark(r, "ok")
            else:
                mark(r, "invalid_amount_or_unit")
        elif r["action"] in ("freeze", "release"):
            status[ident] = "excluded"
        elif r["action"] not in ("refund", "reversal"):
            mark(r, "unknown_action")
    for ident, rows in (conflicts | {k: [v] for k, v in records.items()}).items():
        for r in rows:
            if r["action"] not in ("refund", "reversal"):
                continue
            parent = (r["account_id"], r["original"])
            if r["unit"] != "micros" or r["debit_micros"] <= 0:
                reason = "invalid_amount_or_unit"
            elif parent not in remaining or r["currency_code"] != records[parent]["currency_code"]:
                reason = "original_mismatch"
            elif r["event_time"] < records[parent]["event_time"]:
                reason = "order_unproven"
            else:
                chains[parent][r["event_time"]].append(r)
                continue
            if ident not in conflicts:
                mark(r, reason)
    for parent, times in chains.items():
        uncertain = False
        for stamp, rows in sorted(times.items()):
            ambiguous = len(rows) != 1 or stamp == records[parent]["event_time"]
            for r in rows:
                if (r["account_id"], r["charge_no"]) in conflicts:
                    uncertain = True
                elif ambiguous or uncertain:
                    mark(r, "order_unproven" if ambiguous else "balance_unproven")
                elif r["debit_micros"] > remaining[parent]:
                    mark(r, "over_limit")
                    uncertain = True
                else:
                    remaining[parent] -= r["debit_micros"]
                    mark(r, "ok")
            uncertain |= ambiguous
        if uncertain:
            remaining[parent] = None
    return daily, blocked, status, remaining


def replay(rows, cutoff, declared=()):
    facts, conflicts, retries = collapse(rows, cutoff)
    billing, blocked, status, remaining = ledger(facts["billing"], conflicts["billing"])
    effects, actions, budgets = defaultdict(Counter), defaultdict(Counter), {}
    known = set(declared)
    for table in ("click", "impression"):
        for row in facts[table].values():
            grain = effect_key(row)
            known.add(grain[1:])
            counts = effects[grain]
            if row["quality_version"] == "q1" and row["quality"] in ("valid", "invalid"):
                prefix = "" if row["quality"] == "valid" else "invalid_"
                counts[prefix + table + "_count"] += 1
            else:
                for field in MEASURES["performance"]:
                    if table in SOURCES[field]:
                        blocked["performance", grain, field] = "unknown_quality"
        for candidates in conflicts[table].values():
            for row in candidates:
                grain = effect_key(row)
                known.add(grain[1:])
                for field in MEASURES["performance"]:
                    if table in SOURCES[field]:
                        blocked["performance", grain, field] = "conflict"

    latest = {}
    for account, event, rev in facts["conversion"].keys() | conflicts["conversion"].keys():
        latest[account, event] = max(rev, latest.get((account, event), rev))
    group_status = {}
    for pair, rev in latest.items():
        identity = (*pair, rev)
        action = facts["conversion"].get(identity)
        group = (*identity, "r1")
        parts = [v for k, v in facts["attribution"].items() if k[:4] == group]
        bad = [v for k, vs in conflicts["attribution"].items() if k[:4] == group for v in vs]
        if action is None:
            reason = "latest_conflict"
            for r in conflicts["conversion"][identity]:
                blocked["conversion", (r["event_time"][:10], pair[0]), "conversion_count"] = reason
        else:
            actions[action["event_time"][:10], pair[0]]["conversion_count"] += 1
            reason = "share_conflict" if bad else attribution(action, parts, facts["click"])
        group_status[group] = reason
        for part in parts + bad:
            touch = facts["click"].get((pair[0], part["touch_no"]))
            if touch:
                grain = effect_key(touch)
                if reason == "ok":
                    effects[grain]["weight_ppm"] += part["weight_ppm"]
                else:
                    blocked["performance", grain, "weight_ppm"] = reason

    points, valid_points = {}, set()
    for table in ("campaign", "creative"):
        versions = defaultdict(list)
        for ident, r in facts[table].items():
            versions[ident[:2]].append((r, False))
        for ident, variants in conflicts[table].items():
            versions[ident[:2]].extend((r, True) for r in variants)
        objects = set(versions) | {(a, p if table == "campaign" else x) for a, p, x in known}
        for day in range(1, 4):
            dt = f"2026-01-0{day}"
            end = dt + "T23:59:59Z"
            if end >= cutoff:
                continue
            for account, obj in objects:
                hits = [(r, bad) for r, bad in versions[account, obj] if r["valid_from"] <= end < r["valid_to"]]
                points[dt, table, account, obj] = len(hits)
                if len(hits) == 1 and not hits[0][1]:
                    valid_points.add((dt, table, account, obj))
                if table == "campaign" and len(hits) == 1 and not hits[0][1]:
                    r = hits[0][0]
                    budgets[dt, account, obj, r["currency_code"]] = {"budget_micros": r["budget_micros"]}
    return dict(cutoff=cutoff, retries=retries, facts=facts, conflicts=conflicts, points=points, valid_points=valid_points,
                groups=group_status, ledger=status, remaining=remaining, blocked=blocked,
                performance=dict(effects), conversion=dict(actions), budget=budgets, billing=dict(billing))


def consume(snapshot, name, grain, receipts):
    """只给明确声明的键调用。缺证先阻断，零分母其次，未关窗只允许 CVR 暂估。"""
    require(len(receipts) == len(set(receipts)), "重复来源回执")
    receipts = set(receipts)
    values = snapshot[name].get(grain, {})
    result = {}
    for field in MEASURES[name]:
        why = snapshot["blocked"].get((name, grain, field))
        if not set(SOURCES[field]) <= receipts:
            why = "missing_receipt"
        if name == "budget" and not values:
            why = "missing_version"
        result[field] = (None, "blocked", why) if why else (values.get(field, 0), "verified", "")
    if name == "billing":
        amounts = [v[0] for v in result.values()]
        result["spend_micros"] = ((None, "blocked", "missing_component") if None in amounts
                                  else (amounts[0] - amounts[1] - amounts[2], "verified", ""))
    if name == "performance":
        for metric, n, d, scale in (("ctr", "click_count", "impression_count", 1),
                                    ("cvr", "weight_ppm", "click_count", MILLION)):
            a, b = result[n][0], result[d][0]
            if None in (a, b):
                result[metric] = (None, "blocked", "missing_component")
            elif not b:
                result[metric] = (None, "undefined", "zero_denominator")
            else:
                provisional = metric == "cvr" and instant(snapshot["cutoff"]) < instant(grain[0] + "T00:00:00Z") + 3 * DAY
                result[metric] = ([a, b * scale], "provisional" if provisional else "verified",
                                  "above_one" if a > b * scale else "window_open" if provisional else "")
    return result


def partition_keys(snapshot, name, dt):
    """固定演练分区的逻辑主键。空分区也要核对空集合摘要。"""
    facts = snapshot["facts"]
    if name.startswith("dim_"):
        table = name.split("_")[2]
        keys = [k[2:] for k in snapshot["valid_points"] if k[:2] == (dt, table)]
    elif name.startswith("dwd_"):
        table = name.split("_")[2]
        if table == "attribution":
            keys = [k for k in facts[table] if snapshot["groups"].get(k[:4]) == "ok"
                    and facts["conversion"][k[:3]]["event_time"][:10] == dt]
        else:
            keys = [k[:2] for k, r in facts[table].items() if r["event_time"][:10] == dt
                    and (table != "conversion" or (*k, "r1") in snapshot["groups"])
                    and (table != "billing" or snapshot["ledger"][k] == "ok")]
    elif name == "dws_ad_creative_di":
        keys = {(*effect_key(r)[1:], r["media_id"], r["placement_id"])
                for table in ("impression", "click") for r in facts[table].values() if r["event_time"][:10] == dt}
    else:
        require(name == "ads_ad_performance_di", "未知目标")
        keys = [k[1:] for k in snapshot["performance"] if k[0] == dt]
    return sorted(keys, key=lambda k: tuple((v is not None, v) for v in k))


def expected_output(snapshot, name, dt, fields):
    """输出逐键证据预期。仅用于固定完整样本，回传必须另行提供。"""
    rows = []
    grains = set(snapshot[name]) | {k for n, k, field in snapshot["blocked"] if n == name}
    for grain in sorted(grains):
        if grain[0] != dt:
            continue
        metrics = {}
        for metric, (value, status, why) in consume(snapshot, name, grain, set(snapshot["facts"])).items():
            sources = {"ctr": ("impression", "click"), "cvr": SOURCES["weight_ppm"],
                       "spend_micros": ("billing",)}.get(metric, SOURCES.get(metric))
            window = "n/a"
            if metric in ("weight_ppm", "cvr"):
                window = "closed" if instant(snapshot["cutoff"]) >= instant(dt + "T00:00:00Z") + 3 * DAY else "open"
                if status == "blocked":
                    window = "blocked"
            metrics[metric] = dict(components=value, status=status, reason=why, window=window,
                                   completeness=status != "blocked", source_receipts=list(sources))
        rows.append(dict(grain_key=dict(zip(fields, grain, strict=True)), measures=metrics))
    return rows


if __name__ == "__main__":
    data = fixture("input")["rows"]
    for day in (2, 3, 4):
        state = replay(data, f"2026-01-0{day}T00:00:00Z")
        print(state["cutoff"], "重发", state["retries"])
        for name in MEASURES:
            for grain in sorted(state[name]):
                print(name, grain, consume(state, name, grain, set(data)))
