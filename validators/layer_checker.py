"""按查询作用域区分临时别名、CTE 与实际来源。"""
from graphlib import CycleError, TopologicalSorter

from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope


def key(table):
    return ".".join(p.name for p in table.parts)


def possible_same_target(left, right):
    """仅用于冲突判断。离线无法推断当前库，未限定的同名目标可能命中任一库。"""
    left_db, _, left_name = left.casefold().rpartition(".")
    right_db, _, right_name = right.casefold().rpartition(".")
    return left_name == right_name and (not left_db or not right_db or left_db == right_db)


def conjuncts(expression):
    """只展开当前作用域顶层的 AND，避免误用 OR、否定和子查询内的条件。"""
    term = expression.unnest()
    if isinstance(term, exp.And):
        yield from conjuncts(term.this)
        yield from conjuncts(term.expression)
    else:
        yield term


def lacks_filter(query, alias, column, single):
    where = query.args.get("where")
    if not where:
        return True
    for predicate in conjuncts(where.this):
        if isinstance(predicate, exp.In):
            values = predicate.expressions
        elif isinstance(predicate, exp.Between):
            values = [predicate.args["low"], predicate.args["high"]]
        elif isinstance(predicate, (exp.EQ, exp.GTE, exp.LTE, exp.LT, exp.GT)):
            values = [predicate.expression]
        else:
            continue
        left = predicate.this
        if (isinstance(left, exp.Column) and left.name == column
                and (left.table == alias or (single and not left.table))
                and values and all(isinstance(v, exp.Literal) for v in values)):
            return False
    return True


def links_tables(on, right, earlier):
    if not on or on.find(exp.Or):
        return False
    for term in conjuncts(on):
        if not isinstance(term, (exp.EQ, exp.NullSafeEQ, exp.GTE, exp.LTE, exp.LT, exp.GT)):
            continue
        a, b = term.this.unnest(), term.expression.unnest()
        if isinstance(a, exp.Column) and isinstance(b, exp.Column):
            if (a.table == right and b.table in earlier) or (b.table == right and a.table in earlier):
                return True
    return False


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
        base = query.args.get("from_")
        earlier = {base.this.alias_or_name} if base and base.this.alias_or_name else set()
        for join in query.args.get("joins", []):
            right = join.this.alias_or_name
            if join.kind == "CROSS" or (not join.args.get("using") and
                                        not links_tables(join.args.get("on"), right, earlier)):
                issue("SQL004", join, "缺少可靠的双侧关联条件，请核对关联基数及金额放大风险")
            if right:
                earlier.add(right)
    return dependencies


def check_cycles(edges, issue):
    try:
        tuple(TopologicalSorter(edges).static_order())
    except CycleError:
        issue("MOD001", None, "本批开发脚本存在循环依赖")
