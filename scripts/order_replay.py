"""虚构订单的 Python 分层复算。仅处理内存中的样例，不解释或执行 SQL。"""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP


def pct(numerator, denominator):
    if denominator:
        return str((Decimal(100 * numerator) / denominator).quantize(Decimal("0.01"), ROUND_HALF_UP))
    return None


def rollup(rows):
    buyers = [r for r in rows if r["order_count"]]
    return dict(order_count=sum(r["order_count"] for r in rows), order_users=len(buyers),
                pay_users=sum(r["has_pay"] for r in rows), pay_cents=sum(r["pay_cents"] for r in rows),
                conversion_pct=pct(sum(r["has_pay"] for r in buyers), len(buyers)))


def materialize(data, *, deduplicate=True):
    day = data["dt"]
    users = {row["user_id"]: row for row in data["ods_user_info"]}
    orders = {}
    counts = Counter()
    for row in data["ods_order_info"]:
        key, user = row["order_id"], row["user_id"]
        if key in orders or not key or not user or user not in users:
            raise ValueError("订单键或用户映射无效")
        orders[key] = user
        if row["order_dt"] == day:
            counts[user] += 1

    seen, payments = {}, []
    paid = Counter()
    for row in data["ods_payment_info"]:
        key = row["payment_id"]
        if not key or row["order_id"] not in orders or row["amount_cents"] is None or not row["pay_dt"]:
            raise ValueError("支付必填字段缺失或未知订单")
        if key in seen:
            if seen[key] != row:
                raise ValueError("同一支付流水存在冲突")
            if deduplicate:
                continue
        seen[key] = row
        if row["pay_dt"] == day and row["status"] == "success":
            user = orders[row["order_id"]]
            payments.append(dict(payment_id=key, user_id=user, pay_dt=day,
                                 amount_cents=row["amount_cents"], dt=day))
            paid[user] += row["amount_cents"]
    daily = [dict(user_id=u, order_count=counts[u], has_pay=int(u in paid), pay_cents=paid[u], dt=day)
             for u in sorted(counts.keys() | paid.keys())]
    segments = defaultdict(list)
    for row in daily:
        user = users[row["user_id"]]
        segments[user["region"], user["channel"]].append(row)
    summary = rollup(daily)
    evidence = dict(summary, duplicate_payments=len(payments) - len({p["payment_id"] for p in payments}),
                    missing_fields=sum(any(v is None for v in p.values()) for p in payments),
                    source_cents=sum(r["amount_cents"] for r in seen.values()
                                     if r["pay_dt"] == day and r["status"] == "success"))
    return dict(actual=evidence, dwd=payments, dws=daily, ads=[dict(summary, dt=day)],
                segments=[dict(region=k[0], channel=k[1], **rollup(v)) for k, v in sorted(segments.items())])


def diagnostics(data):
    day = data["dt"]
    rows = {r["payment_id"]: r for r in data["ods_payment_info"] if r["status"] == "success"}
    detail_counts = Counter(r["order_id"] for r in data["ods_order_detail"])
    gross = sum(r["amount_cents"] for r in rows.values() if r["pay_dt"] == day)
    refund = sum(r["amount_cents"] for r in data["ods_refund_info"] if r["refund_dt"] == day)
    return dict(exploded_cents=sum(r["amount_cents"] * detail_counts[r["order_id"]]
                                    for r in rows.values() if r["pay_dt"] == day),
                refund_cents=refund, cash_flow_cents=gross - refund)
