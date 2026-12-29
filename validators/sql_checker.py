"""只解析文件，不执行语句。检查报告不写入源 SQL 或解析器原始报错。"""
import logging
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from . import layer_checker, naming_checker, security_checker

# SQLGlot 对未知命令的回退警告可能携带原文。
logging.getLogger("sqlglot").addHandler(logging.NullHandler())
logging.getLogger("sqlglot").propagate = False


def line_number(node):
    if node is None:
        return None
    return min((x.meta["line"] for x in node.walk() if "line" in x.meta), default=None)


def projections(query):
    # 集合运算的括号由 SQLGlot 表示为 Subquery。仅剥离透明包装，
    # 不向下遍历 FROM 子查询或 CTE，也不把未知分支当作空分支。
    while isinstance(query, (exp.Subquery, exp.Paren)):
        if any(v for k, v in query.args.items() if k != "this"):
            yield None
            return
        query = query.this
    if isinstance(query, exp.Select):
        yield query
    elif isinstance(query, exp.SetOperation):
        yield from projections(query.this)
        yield from projections(query.expression)
    else:
        yield None


def inspect(files, stage, dialect, day, policy, column, roots, approved=None, *, vocabulary=None):
    if policy["parser"] != "sqlglot==" + sqlglot.__version__:
        raise ValueError("SQLGlot 版本不一致，请按 requirements.txt 安装")
    schemas = {} if approved is None else approved.copy()
    issues, checked, edges, unknown = [], [], {}, set()
    etl_targets = set()
    rules = policy["rules"]
    filename, number = "", 0

    def issue(code, node, evidence, *, line=None):
        rule = rules[code]
        issues.append(dict(code=code, severity=rule["severity"], file=filename,
                           statement=number, line=line or line_number(node),
                           evidence=evidence, rework=stage))

    def inspect_tree(tree):
        if not security_checker.check(tree, stage, filename, day, column, dialect, issue):
            return
        if isinstance(tree, exp.Create):
            table = layer_checker.key(tree.this.this)
            if table in schemas:
                issue("DEV001", tree, "同一目标重复建表")
            schemas[table] = naming_checker.definition(tree, roots, policy["upstream"], column, issue,
                                                       vocabulary=vocabulary)
            return
        for query in tree.find_all(exp.Select):
            if not query.expressions:
                issue("SQL001", query, "SELECT 缺少查询列")
            for field in query.expressions:
                if field.is_star:
                    issue("SQL002", field, "请逐列声明输出，不使用通配符")
        target = None
        if isinstance(tree, exp.Insert):
            target = layer_checker.key(tree.this)
            naming_checker.check_name(tree.this, roots, policy["upstream"], issue, table=True)
            if vocabulary:
                naming_checker.check_target(tree.this, vocabulary, issue)
                if filename not in {"init.sql", tree.this.name + ".sql"}:
                    issue("NAM001", tree.this, "ETL 脚本须按目标表名命名")
            schema = schemas.get(target)
            if not schema:
                issue("DEV001", tree.this, "写入目标不在已审批设计中")
            else:
                if schema["partitioned"] != bool(tree.this.args.get("partition")):
                    issue("DEV001", tree.this, "静态分区与设计不一致")
                for branch in projections(tree.expression):
                    if branch is None:
                        issue("DEV001", tree, "无法确认查询分支的输出列")
                        continue
                    if vocabulary:
                        naming_checker.check_projection(branch, vocabulary, issue)
                    if [x.output_name for x in branch.expressions] != schema["columns"]:
                        issue("DEV001", branch, "输出名称或顺序与设计不一致，请显式列出字段及别名")
        deps = layer_checker.sources(tree, target, schemas, policy, column, issue)
        unknown.update(deps - schemas.keys())
        if target:
            edges.setdefault(target, set()).update(deps)
            if filename.casefold() != "init.sql":
                etl_targets.add(target)

    for filename, data in sorted(files.items()):
        if not filename.lower().endswith(".sql"):
            continue
        number = 0
        checked.append(filename)
        try:
            text = data.decode("utf-8-sig")
            tokens = sqlglot.tokenize(text, read=dialect)
            for index, token in enumerate(tokens):
                if token.token_type.name == "COMMA" and (index + 1 == len(tokens) or
                        tokens[index + 1].token_type.name in {"FROM", "R_PAREN", "SEMICOLON", "COMMA"}):
                    issue("SQL001", None, "存在多余逗号", line=token.line)
            trees = [t for t in sqlglot.parse(text, read=dialect)
                     if t is not None and not isinstance(t, exp.Semicolon)]
            if vocabulary and stage == "model_development" and filename != "init.sql" and not any(
                    isinstance(t, exp.Insert) for t in trees):
                issue("NAM001", None, "独立 ETL 文件需包含对应目标的写入语句")
            if not trees:
                issue("SQL001", None, "没有可检查语句")
            for number, tree in enumerate(trees, 1):
                inspect_tree(tree)
        except (SqlglotError, RecursionError, UnicodeError, ValueError) as exc:
            errors = getattr(exc, "errors", None)
            issue("SQL001", None, "目标方言解析或作用域检查失败",
                  line=errors[0].get("line") if errors else None)
    if stage == "model_development":
        filename, number = "<batch>", 0
        layer_checker.check_cycles(edges, issue)
        if not etl_targets or set(schemas) != etl_targets:
            issue("DEV001", None, "ETL 必须覆盖已批准的全部目标表")
    return dict(parser=policy["parser"], dialect=dialect, stage=stage, checked=checked,
                schemas=schemas, issues=issues, blocked=any(i["severity"] == "block" for i in issues),
                partition_metadata_missing=sorted(unknown),
                manual=policy["manual"], execution_required=policy["evidence"], executed=False)
