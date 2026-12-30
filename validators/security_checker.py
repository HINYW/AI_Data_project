"""仅接收约定的离线脚本形态，未知命令拒绝交付。"""
from datetime import date
from sqlglot import exp


def check(tree, stage, filename, day, column, dialect, issue):
    def deny(reason):
        issue("SEC001", tree, reason, check="write_scope" if isinstance(tree, (exp.Insert, exp.Create))
              else "SEC001")

    def ordinary_target(table):
        return (len(table.parts) <= 2 and all(isinstance(p, exp.Identifier) and p.name
                and "." not in p.name for p in table.parts)
                and all(k in {"this", "db", "partition"} or not v for k, v in table.args.items()))

    for node in tree.walk():
        if (node is not tree and isinstance(node, (exp.DDL, exp.DML))) or isinstance(
                node, (exp.Command, exp.Into, exp.Directory, exp.QueryTransform, exp.LocationProperty)):
            deny("含嵌套写入、外部路径或不支持的命令")
            return False
        if isinstance(node, exp.ReadCSV):
            deny("禁止外部文件读取")
            return False
        if isinstance(node, exp.Anonymous) and node.name.lower() in {
                "reflect", "reflect2", "java_method", "load_file", "read_file", "system", "exec"}:
            deny("禁止反射、系统调用或外部文件函数")
            return False
        if isinstance(node, exp.Table) and (not isinstance(node.this, exp.Identifier)
                                            or any("/" in p.name or "\\" in p.name for p in node.parts)):
            deny("只接受普通表引用")
            return False

    if isinstance(tree, (exp.Select, exp.SetOperation)):
        if stage == "model_design":
            issue("DEV001", tree, "设计脚本仅接收显式建表定义")
            return False
        return True
    if isinstance(tree, exp.Create) and stage == "model_design" and filename == "schema.sql":
        if (tree.kind != "TABLE" or tree.args.get("replace") or tree.expression
                or not isinstance(tree.this, exp.Schema) or not isinstance(tree.this.this, exp.Table)):
            deny("仅支持显式列定义的 CREATE TABLE")
            return False
        if (not ordinary_target(tree.this.this) or tree.this.this.args.get("partition")
                or any(v and k not in {"this", "kind", "exists", "properties"} for k, v in tree.args.items())):
            deny("建表目标或修饰项超出可核对范围")
            return False
        for prop in (tree.args.get("properties") or exp.Properties()).expressions:
            if isinstance(prop, exp.PartitionedByProperty):
                continue
            if isinstance(prop, exp.FileFormatProperty) and prop.this.name.lower() in {"orc", "parquet"}:
                if dialect == "hive" and not prop.args.get("hive_format"):
                    issue("SQL001", prop, "Hive 样例使用 STORED AS")
                continue
            if not isinstance(prop, exp.SchemaCommentProperty):
                deny("存储属性超出离线支持范围")
                return False
        return True
    if isinstance(tree, exp.Insert) and stage == "model_development":
        if not isinstance(tree.this, exp.Table) or not isinstance(tree.expression, (exp.Select, exp.SetOperation)):
            deny("仅支持 INSERT [OVERWRITE] TABLE … SELECT")
            return False
        if (filename.rsplit("/", 1)[-1].casefold() == "init.sql" or not ordinary_target(tree.this)
                or any(v and k not in {"this", "expression", "overwrite", "with_"}
                       for k, v in tree.args.items())):
            deny("初始化脚本只读，写入仅接受普通库表和显式列序，不允许附加写入范围")
            return False
        part = tree.this.args.get("partition")
        if part or tree.args.get("overwrite"):
            predicates = part.expressions if part else []
            eq = predicates[0] if len(predicates) == 1 else None
            if not (isinstance(eq, exp.EQ) and isinstance(eq.this, exp.Column) and not eq.this.table
                    and eq.this.name == column and isinstance(eq.expression, exp.Literal)
                    and eq.expression.is_string and day and eq.expression.this == day
                    and date.fromisoformat(day).isoformat() == day):
                deny("分区写入和覆盖必须限定到本需求的单个静态日期分区")
                return False
        return True
    deny("当前阶段禁止该语句类型或无法可靠解析")
    return False
