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


def definition(tree, roots, layers, column, issue):
    table = tree.this.this
    check_name(table, roots, layers, issue, table=True)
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
    names = [c.name for c in cols if not partitions or c.name != column]
    if not names:
        issue("DEV001", table, "至少需要一个非分区字段")
    return {"columns": names, "partitioned": bool(partitions)}
