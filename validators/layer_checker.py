"""按查询作用域区分临时别名、CTE 与实际来源。"""
from graphlib import CycleError, TopologicalSorter

from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope


def key(table):
    return ".".join(p.name for p in table.parts)


def lacks_filter(query, alias, column, single):
    where = query.args.get("where")
    if not where:
        return True
    for predicate in where.find_all(exp.EQ, exp.GTE, exp.LTE, exp.LT, exp.GT, exp.In, exp.Between):
        if predicate.find_ancestor(exp.Select) is not query:
            continue
        left = predicate.this
        if (isinstance(left, exp.Column) and left.name == column
                and (left.table == alias or (single and not left.table))
                and not predicate.find_ancestor(exp.Or) and predicate.find(exp.Literal)):
            return False
    return True


def sources(tree, target, schemas, policy, column, issue):
    dependencies = set()
    for scope in traverse_scope(tree):
        query = scope.expression
        if not isinstance(query, exp.Select):
            continue
        selected = scope.selected_sources
        for alias, (_, table) in selected.items():
            if not isinstance(table, exp.Table):
                continue
            name = key(table)
            dependencies.add(name)
            if target:
                layer = tree.this.name.split("_")[0]
                source_layer = table.name.split("_")[0]
                allowed = policy.get("demo_sources", {}).get(target, [])
                if name == target or (source_layer not in policy["upstream"].get(layer, []) and name not in allowed):
                    issue("MOD001", table, "存在自引用、未知来源层或不允许的上游层")
            if schemas.get(name, {}).get("partitioned") and lacks_filter(query, alias, column, len(selected) == 1):
                issue("SQL003", table, "已知分区表未找到直接日期过滤，需核对读取范围")
        for join in query.args.get("joins", []):
            on = join.args.get("on")
            if join.args.get("using"):
                continue
            refs = {c.table for c in on.find_all(exp.Column)} if on else set()
            if (join.kind == "CROSS" or not on or len(refs) < 2
                    or join.this.alias_or_name not in refs or on.find(exp.Or)):
                issue("SQL004", join, "缺少可靠的双侧关联条件，请核对关联基数及金额放大风险")
    return dependencies


def check_cycles(edges, issue):
    try:
        tuple(TopologicalSorter(edges).static_order())
    except CycleError:
        issue("MOD001", None, "本批开发脚本存在循环依赖")
