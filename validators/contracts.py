"""按 AST 核对设计字典与验证计划。只反馈位置和差异类别。"""
import json
import re
from decimal import Decimal, DecimalException

from sqlglot import exp


def document(data):
    def unique(items):
        result = {}
        for name, value in items:
            if name in result:
                raise ValueError("重复键")
            result[name] = value
        return result

    def invalid(_):
        raise ValueError("非法数值")

    # 直接从原始十进制文本转换，保留整数和小数的类型差异，不经过 float。
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique,
                          parse_float=Decimal, parse_constant=invalid)
    except DecimalException:
        raise ValueError("十进制数超出解析范围") from None


def physical_type(value):
    """只接受明确的标量类型，不用字典字符串生成 SQL。"""
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    if text in {"TINYINT", "SMALLINT", "INT", "BIGINT", "FLOAT", "DOUBLE", "STRING",
                "BOOLEAN", "BINARY", "DATE", "TIMESTAMP"}:
        return text
    decimal = re.fullmatch(r"DECIMAL\s*\(\s*([0-9]{1,2})\s*,\s*([0-9]{1,2})\s*\)", text)
    if decimal:
        p, s = map(int, decimal.groups())
        if 0 <= s <= p <= 38 and p:
            return "DECIMAL", p, s
    sized = re.fullmatch(r"(VAR)?CHAR\s*\(\s*([0-9]{1,5})\s*\)", text)
    if sized:
        n = int(sized[2])
        if 1 <= n <= (65535 if sized[1] else 255):
            return "VARCHAR" if sized[1] else "CHAR", n
    return None


def dictionary(trees, obj, dialect, fail):
    tables = obj.get("tables") if isinstance(obj, dict) else None
    if not isinstance(tables, dict) or not tables or tables.keys() != trees.keys():
        fail("tables", "字典与 DDL 表集合不一致或为空")
        return
    for table, (number, tree) in trees.items():
        record = tables[table]
        columns = record.get("columns") if isinstance(record, dict) else None
        definitions = list(tree.this.expressions)
        part = tree.find(exp.PartitionedByProperty)
        field = part.this.expressions[0] if part and part.this.expressions else None
        if isinstance(field, exp.ColumnDef):
            definitions.append(field)
        if not isinstance(columns, list) or len(columns) != len(definitions):
            fail("columns", "字典列清单缺失或列数不符", number, tree)
            continue
        if record.get("partition") != (field.name if field else None):
            fail("partition", "字典分区与建表定义不符", number, tree)
        for i, (decl, entry) in enumerate(zip(definitions, columns)):
            path = f"columns[{i}]"
            if not isinstance(entry, dict) or entry.get("name") != decl.name:
                fail(path + ".name", "字段名称或顺序与 DDL 不一致", number, decl)
                continue
            kind = decl.kind if isinstance(decl, exp.ColumnDef) else None
            actual = physical_type(kind.sql(dialect=dialect)) if isinstance(kind, exp.DataType) else None
            if actual is None or actual != physical_type(entry.get("type")):
                fail(path + ".type", "类型、长度或精度不一致，或超出可核对范围", number, decl)


def assertions(trees, obj, projections, fail):
    if not isinstance(obj, dict) or not obj or not trees:
        fail("assertions", "缺少可核对的查询或断言")
        return
    seen = set()
    for number, tree in trees:
        first = None
        for index, query in enumerate(projections(tree), 1):
            location = f"Q{number:02}/branch[{index}]"
            if query is None:
                fail(location, "无法确认外层输出分支", number, tree)
                continue
            names = []
            for i, field in enumerate(query.expressions):
                name = field.output_name
                if (field.unalias().unnest().is_star or not isinstance(field, (exp.Column, exp.Alias))
                        or not name.strip() or name == "*"):
                    fail(f"{location}/output[{i}]", "输出须为明确的列或带别名的表达式", number, field)
                names.append(name)
            if first is not None:
                if names != first:
                    fail(location, "集合分支的输出名称或顺序不一致", number, query)
                continue
            first = names
            for i, name in enumerate(names):
                path = f"{location}/output[{i}]"
                spec = obj.get(name)
                if name.casefold() in seen:
                    fail(path, "查询间或查询内存在重复输出名", number, query.expressions[i])
                seen.add(name.casefold())
                if not isinstance(spec, dict) or spec.get("query", f"Q{number:02}") != f"Q{number:02}":
                    fail(path, "缺少同名断言或查询编号不匹配", number, query.expressions[i])
    if len(seen) != len(obj):
        fail("assertions", "断言数量与唯一输出数量不符")
