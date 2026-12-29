"""目标表和列的命名、词根及列顺序。源系统物理字段不改名。"""
import re
from sqlglot import exp

NAME = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")


def check_name(node, roots, layers, issue, *, table=False):
    name = node.name
    code = "NAM001" if table else "NAM002"
    parts = name.split("_")
    if (not NAME.fullmatch(name) or name in {"select", "from", "where", "group", "table", "order"}
            or (table and (len(parts) < 2 or parts[0] not in layers))):
        issue(code, node, "名称不符合小写下划线、分层前缀或保留字要求")
    elif not roots:
        issue("NAM002", node, "缺少适用且有效的标准词根，请先确认来源")
    elif missing := sorted(set(parts) - roots):
        issue("NAM002", node, "未登记词根 " + ", ".join(missing))


def check_target(table, vocabulary, issue):
    if table.catalog or (table.db and table.db not in vocabulary.names["databases"]):
        issue("NAM001", table, "目标库名不在适用范围，或包含不支持的目录层级")
    if not vocabulary.accepts("tables", table.name):
        issue("NAM001", table, "目标表组合未批准，请核对正式名称和分层")


def check_projection(branch, vocabulary, issue):
    # 限于单层直取。表达式、子查询和多源未限定列留待血缘复核。
    source = branch.args.get("from_")
    if source is None:
        return
    aliases = {}
    source_count = 0

    def collect(source_table):
        nonlocal source_count
        source_count += 1
        table = source_table
        alias = ""
        while isinstance(table, (exp.Subquery, exp.Paren)):
            if table.alias_column_names or table.args.get("joins"):
                issue("NAM002", table, "括号来源含列重命名或复杂关联，请显式展开来源")
                return
            alias = alias or table.alias
            table = table.this
        if isinstance(table, exp.Table):
            key = (alias or table.alias_or_name).casefold()
            joins = table.args.get("joins", [])
            if key in aliases or table.alias_column_names or (alias and joins):
                issue("NAM002", source_table, "来源别名歧义或包含列重命名，无法核对直接来源")
                return
            aliases[key] = table.name
            for join in joins:
                collect(join.this)

    collect(source.this)
    for join in branch.args.get("joins", []):
        collect(join.this)
    for output in branch.expressions:
        col = output.unalias().unnest()
        if isinstance(col, exp.Column):
            qualifier, field = col.table, col.name
        elif (isinstance(col, exp.Dot) and isinstance(col.expression, exp.Identifier)
              and isinstance(col.this, exp.Paren) and isinstance(col.this.unnest(), exp.Column)):
            # SQLGlot 将 (别名).字段 表示成 Dot；只核对可识别的直接来源。
            qualifier, field = col.this.unnest().name, col.expression.name
        else:
            continue
        table = aliases.get(qualifier.casefold()) if qualifier else None
        if not qualifier and source_count == 1:
            table = next(iter(aliases.values()), None)
        if table is None and (not qualifier or source_count == len(aliases)):
            if any(f"{name}.{field}".casefold() in vocabulary.sources for name in aliases.values()):
                issue("NAM002", output, "已登记字段须明确指定有效的来源别名")
            continue
        expected = vocabulary.sources.get(f"{table}.{field}".casefold()) if table else None
        if expected and output.output_name != expected:
            issue("NAM002", output, "直接来源字段映射与已审名称不一致，请核对来源及输出别名")


def definition(tree, roots, layers, column, issue, *, vocabulary=None):
    table = tree.this.this
    check_name(table, roots, layers, issue, table=True)
    if vocabulary:
        check_target(table, vocabulary, issue)
    cols = list(tree.this.expressions)
    partitions = list(tree.find_all(exp.PartitionedByProperty))
    if partitions:
        fields = partitions[0].this.expressions
        if len(partitions) != 1 or len(fields) != 1 or fields[0].name != column:
            issue("DEV001", table, "仅支持单个约定日期分区")
        elif isinstance(fields[0], exp.ColumnDef):
            cols.append(fields[0])
        elif column not in {c.name for c in cols}:
            issue("DEV001", table, "分区字段未定义")
    seen = set()
    for col in cols:
        if not isinstance(col, exp.ColumnDef) or not col.kind or col.name.casefold() in seen:
            issue("NAM002", col, "字段缺少类型、重复或定义不受支持")
            continue
        seen.add(col.name.casefold())
        check_name(col, roots, layers, issue)
        if vocabulary:
            kind = "partitions" if partitions and col.name == column else "fields"
            if not vocabulary.accepts(kind, col.name):
                if vocabulary.aliases.intersection(col.name.split("_")):
                    issue("NAM002", col, "来源别名不能作为目标词根，请核对标准名称")
                else:
                    issue("NAM002", col, "字段、指标或分区组合未批准，请核对使用位置")
    names = [c.name for c in cols if not partitions or c.name != column]
    if not names:
        issue("DEV001", table, "至少需要一个非分区字段")
    return {"columns": names, "partitioned": bool(partitions)}
