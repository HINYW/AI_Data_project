"""只在内存中求值已核对的固定演练查询。没有任意 SQL 或数据库执行入口。"""
import hashlib
from decimal import Decimal

import sqlglot
from sqlglot import exp
from sqlglot.executor import execute

# SQLGlot 的 Python 求值器只接收以下可信样例，包含故意省略 DISTINCT 的反例。
# 新增或修改脚本时必须先人工审查其内容与内存执行兼容性。
APPROVED = {
    "init.sql": {"c4d6baf47ab3c69d0815ae4169652d255640e10afc5f5e96457977fe88145735"},
    "dwd.sql": {"bb3d60600601f8d19248075ab0cc75474b2e83d7370646142ea42638303df21c",
                "be4119748f32f15dc4653ad205b48a6e5a0adbba37b9743a1d51dda96f04420c"},
    "dws.sql": {"7ab8e808b0809baa4a492b3c2416ddad7b5d0ebc297267040f43dfc10cbfe147"},
    "ads.sql": {"c9142feec9ea7810665d3ffb076904b16f8bf28f94f651bb6129517501d88fa7"},
    "checks.sql": {"56cd7af016827217697ac448a01bef660f53f5dbcb3600c3e92fae7795fcc708"},
}


def evaluate(data, scripts, dialect):
    tables = {k: v for k, v in data.items() if k.startswith("ods_")}
    actual = {}
    for name, allowed in APPROVED.items():
        sql = scripts[name]
        if hashlib.sha256(sql).hexdigest() not in allowed:
            raise ValueError(f"未审核的演练脚本 {name}，停止内存求值")
        for tree in sqlglot.parse(sql.decode(), read=dialect):
            # 只向求值器传入 SELECT。分区由 Python 附到临时结果上。
            query = tree.expression if isinstance(tree, exp.Insert) else tree
            if not isinstance(query, exp.Select):
                raise ValueError("仅支持已核对的查询")
            if name == "ads.sql":
                projection = query.expressions[-1]
                if not isinstance(projection.this, exp.Cast):
                    raise ValueError("概览精度定义不匹配")
                projection.this.replace(projection.this.this)
            result = execute(query, tables=tables)
            rows = [dict(zip(result.columns, row, strict=True)) for row in result.rows]
            if isinstance(tree, exp.Insert):
                tables[tree.this.name] = [dict(row, dt=data["dt"]) for row in rows]
            elif name == "init.sql" and rows:
                raise ValueError("冲突流水不允许进入支付明细")
            elif name == "checks.sql":
                if len(rows) != 1:
                    raise ValueError("每项校验查询必须仅返回一行")
                actual.update(rows[0])
    if actual["conversion_pct"] is not None:
        actual["conversion_pct"] = format(Decimal(str(actual["conversion_pct"])), ".2f")
    return actual
