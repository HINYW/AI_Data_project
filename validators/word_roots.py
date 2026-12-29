"""仅在内存解释个人标准词根。词根释义、映射和例外依据不进入工作流。"""
from dataclasses import dataclass
from datetime import date
import json
import re

from scripts.personal_knowledge import SENSITIVE, distinct, valid_source

NAME = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
TOKEN = re.compile(r"[a-z][a-z0-9]*")
RESERVED = {"select", "from", "where", "group", "table", "order", "insert", "create",
            "database", "partition", "join", "union", "as", "by", "null", "drop"}
GROUPS = {"tables", "databases", "fields", "metrics", "partitions"}


def require(ok):
    if not ok:
        raise ValueError("标准词根格式、重名、来源映射或组合无效，请在本机核对。")


def unique_names(values):
    require(isinstance(values, list) and all(isinstance(x, str) for x in values))
    require(len(values) == len(set(values)))
    return set(values)


@dataclass(frozen=True, repr=False)
class Vocabulary:
    digest: str
    roots: set
    names: dict
    aliases: set
    sources: dict
    exceptions: set

    def accepts(self, kind, name):
        return name in self.names[kind] or (kind == "fields" and
                (name in self.names["metrics"] or name in self.exceptions))

    def directory(self, path, tables, day):
        # 只解析逻辑名称，不触碰文件系统。表和日期须属于本次设计。
        parts = path.split("/")
        if len(parts) != 5 or parts[:2] != ["", "warehouse"]:
            return False
        db, table, part = parts[2:]
        key, sep, value = part.partition("=")
        return bool(db in self.names["databases"] and table in self.names["tables"]
                    and tables.get(db + "." + table, {}).get("partitioned") and sep
                    and key in self.names["partitions"] and value == day
                    and date.fromisoformat(value).isoformat() == day)


def parse(content, digest):
    """每个绑定版本包含一份闭合字典，不跨版本、角色或主题拼接许可。"""
    try:
        obj = json.loads(content, object_pairs_hook=distinct)
        require(isinstance(obj, dict) and obj.keys() == GROUPS | {
            "roots", "aliases", "sources", "exceptions"})
        roots, aliases, sources, exceptions = (obj[k] for k in (
            "roots", "aliases", "sources", "exceptions"))
        require(all(isinstance(x, dict) for x in (roots, aliases, sources, exceptions)))
        require(roots and all(TOKEN.fullmatch(k) and isinstance(v, str) and valid_source(v) and not SENSITIVE.search(v)
                              for k, v in roots.items()))
        require(all(TOKEN.fullmatch(k) and k not in roots and isinstance(v, str) and v in roots
                    for k, v in aliases.items()))
        names = {kind: unique_names(obj[kind]) for kind in GROUPS}
        require(names["tables"] and names["fields"])
        seen = set()
        for kind, values in names.items():
            for name in values:
                parts = name.split("_")
                require(NAME.fullmatch(name) and name not in RESERVED and name not in seen
                        and set(parts) <= roots.keys() and len(parts) == len(set(parts)))
                seen.add(name)
                if kind == "tables":
                    require(len(parts) >= 2 and parts[0] in {"ods", "dim", "dwd", "dws", "ads"})
        require(names["partitions"] <= {"dt"})
        # 仅允许经批准的历史字段组合。不能豁免词根、保留字或拼写。
        for name, reason in exceptions.items():
            require(NAME.fullmatch(name) and name not in seen | RESERVED
                    and set(name.split("_")) <= roots.keys()
                    and len(name.split("_")) == len(set(name.split("_")))
                    and isinstance(reason, str) and valid_source(reason) and not SENSITIVE.search(reason))
        targets = names["fields"] | names["metrics"] | exceptions.keys()
        require(all(re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", k)
                    and isinstance(v, str) and v in targets for k, v in sources.items()))
        return Vocabulary(digest, set(roots), names, set(aliases), sources, set(exceptions))
    except (TypeError, ValueError, RecursionError):
        raise ValueError("标准词根格式、重名、来源映射或组合无效，请在本机核对。") from None


def select(bound):
    applicable = [(key, item) for key, item in bound.items() if item["category"] == "标准词根"]
    if len(applicable) != 1:
        return None
    key, item = applicable[0]
    try:
        return parse(item["content"], key)
    except ValueError:
        return None


def inspect_manifest(raw, vocabulary, tables, day):
    """可选的设计附件只陈述本次名称，不能提供许可或例外。"""
    try:
        obj = json.loads(raw, object_pairs_hook=distinct)
        require(isinstance(obj, dict) and obj and obj.keys() <= {"metrics", "directories"})
        for kind, values in obj.items():
            require(unique_names(values))
            for name in values:
                if kind == "metrics":
                    require(vocabulary.accepts(kind, name))
                else:
                    require(vocabulary.directory(name, tables, day))
    except (TypeError, ValueError, RecursionError):
        raise ValueError("指标或 HDFS 逻辑目录清单无效，请核对版本、目标表和分区。") from None
