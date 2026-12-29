"""本机个人知识登记与复核。运行 python -m scripts.personal_knowledge --help。"""
import argparse
from contextlib import ExitStack
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import unicodedata

from scripts import enterprise_guard as guard
from scripts.check_knowledge import CATEGORIES, IDENTIFIER, ROOT, resolve_dialect, validate_domain
from workflow.state import WorkflowError, atomic, encode, locked, now

TAGS = CATEGORIES | {"环境兼容", "广告业务过程与总线矩阵", "加载与回补", "历史案例与异常"}
FIELDS = {"id", "version", "topic", "category", "source_kind", "source", "section", "domain",
          "roles", "dialect", "expires", "content", "exceptions", "examples", "checks", "impact"}
ACTIONS = {"submit": ("draft", "pending"), "approve": ("pending", "active"),
           "reject": ("pending", "rejected"), "deprecate": ("active", "deprecated"),
           "dismiss": ("conflict", "rejected"), "flag": ("active", "disputed"),
           "resolve": ("disputed", "active"), "retire": ("disputed", "deprecated")}
SENSITIVE = re.compile(
    r"(?i)jdbc:|://|(?:password|passwd|token|api[_-]?key|secret|密码|密钥|口令)\s*[:=：]"
    r"|BEGIN [\w ]*PRIVATE KEY|(?:ghp_|github_pat_|sk-)[\w-]{12,}|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|[\w.+-]+@[\w.-]+\.\w+|[a-z]:[\\/]|/(?:Users|home)/|[\x00-\x08\x0b-\x1f\u202a-\u202e]"
)


class KnowledgeError(ValueError):
    """仅返回固定错误说明，避免用户输入进入日志。"""


def require(ok, message):
    if not ok:
        raise KnowledgeError(message)


def utc_day():
    return datetime.now(timezone.utc).date()


def fingerprint(data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def distinct(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "JSON 键重复。")
    return result


def parse(path, extract=False):
    """Markdown 使用 TOML 元数据。虚构材料仅提取明确标注的候选句，绝不执行指令。"""
    require(path.stat().st_size <= 256_000, "材料过大。")
    raw = path.read_text(encoding="utf-8-sig")
    suffix = path.suffix.lower()
    if suffix == ".md":
        require(raw.startswith("+++\n"), "Markdown 缺少 TOML 元数据。")
        meta, sep, body = raw[4:].partition("\n+++\n")
        require(sep, "Markdown 元数据未闭合。")
        obj = tomllib.loads(meta)
        require(not {"content", "candidates"}.intersection(obj), "正文重复。")
        if extract:
            obj["candidates"] = [
                line.removeprefix("- 候选：").strip()
                for line in body.splitlines() if line.startswith("- 候选：")]
        else:
            obj["content"] = body.strip()
    elif suffix == ".json":
        obj = json.loads(raw, object_pairs_hook=distinct)
    elif suffix == ".toml":
        obj = tomllib.loads(raw)
    else:
        raise KnowledgeError("仅接受 Markdown、JSON 或 TOML。")
    require(isinstance(obj, dict), "条目结构无效。")
    if not extract:
        return [obj]
    candidates = obj.pop("candidates", None)
    require(obj.get("source_kind") == "fictional" and isinstance(candidates, list)
            and 0 < len(candidates) <= 50 and "content" not in obj, "仅支持明确标注的虚构候选材料。")
    return [dict(obj, id=f"{obj['id']}_{i}", topic=f"{obj['topic']}_{i}", content=line)
            for i, line in enumerate(candidates, 1)]


def valid_source(text):
    # 兼容字符如 №、℡ 在 NFKC 后会变成字母，需先检查原文。
    if not any(ch.isalnum() for ch in text):
        return False
    value = unicodedata.normalize("NFKC", text).casefold()
    token = "".join(ch for ch in value if ch.isalnum())
    return bool(token) and token not in {
        "未知", "无", "待确认", "待填写", "待补充", "暂无", "不详", "空", "无来源",
        "无出处", "未提供", "待定", "暂无来源", "暂无出处", "未注明", "不适用",
        "来源不明", "无依据", "未提供来源", "待补", "未填写", "待查", "无记录",
        "todo", "na", "tbd", "unknown", "none", "null", "placeholder", "notprovided"}


def validate(item, roles):
    require(isinstance(item, dict) and item.keys() == FIELDS, "字段不全或含未允许字段，需独立来源与适用范围。")
    for key in FIELDS - {"version", "roles"}:
        value = item[key]
        require(isinstance(value, str) and value.strip() and not SENSITIVE.search(value),
                "条目为空、缺少来源或可能含敏感信息。")
    require(all(IDENTIFIER.fullmatch(item[k]) for k in ("id", "topic", "domain"))
            and type(item["version"]) is int and item["version"] > 0, "标识或版本无效。")
    require(item["category"] in TAGS and item["dialect"] in {"spark", "hive"}, "类别或引擎无效。")
    require(isinstance(item["roles"], list) and item["roles"] and set(item["roles"]) <= roles
            and len(set(item["roles"])) == len(item["roles"]), "角色无效。")
    require(item["source_kind"] in {"public", "experience", "fictional"}
            and all(valid_source(item[key])
                    for key in ("source", "section")), "缺少可追溯来源。")
    require(date.fromisoformat(item["expires"]).isoformat() == item["expires"], "有效期格式应为 yyyy-MM-dd。")


def overlap(a, b):
    return (a["domain"] == b["domain"] and a["dialect"] == b["dialect"]
            and not set(a["roles"]).isdisjoint(b["roles"]))


class Registry:
    """由本机单一事件文件重放索引，历史版本只追加。"""
    def __init__(self, roles):
        self.roles = roles
        self.events = []
        self.items = {}
        self.status = {}
        self.conflicts = {}
        self.dispute_events = {}
        self.saved_count = 0

    def collisions(self, item, day):
        """相同主题在域与引擎内共享。不同主题仅对相交角色检查重复正文。"""
        return sorted(key for key, old in self.items.items()
                      if old["id"] != item["id"] and old["domain"] == item["domain"]
                      and old["dialect"] == item["dialect"]
                      and self.status[key] in {"pending", "active", "disputed"}
                      and old["expires"] >= day
                      and (old["topic"] == item["topic"] or
                           (overlap(old, item) and old["content"].strip() == item["content"].strip())))

    def unresolved_keys(self):
        # 未裁决冲突双方都应保留，原条目过期或退役不代表候选已经裁决。
        keys = {key for key, status in self.status.items() if status in {"disputed", "conflict"}}
        for key, targets in self.conflicts.items():
            if self.status[key] == "conflict":
                keys.update(targets)
        return keys

    def blocked_topics(self):
        return {(item["domain"], item["dialect"], item["topic"])
                for key in self.unresolved_keys() for item in (self.items[key],)}

    def apply(self, event, *, replay=False):
        require(event["previous"] == (fingerprint(self.events[-1]) if self.events else None),
                "事件顺序或摘要异常。")
        action, key = event["action"], event["digest"]
        day = datetime.fromisoformat(event["time"]).astimezone(timezone.utc).date()
        require(day <= datetime.now(timezone.utc).date(), "事件时间异常。")
        if action == "register":
            item = event["item"]
            # 旧角色仍可回放历史。新写入和当前选择始终使用现行角色。
            roles = self.roles
            if event.get("format", 1) == 2:
                recorded = event.get("roles_at_registration")
                require(isinstance(recorded, list) and recorded
                        and all(isinstance(r, str) and IDENTIFIER.fullmatch(r) for r in recorded)
                        and recorded == sorted(set(recorded)), "登记角色快照缺失或无效。")
                if replay:
                    roles = set(recorded)
            elif replay:
                roles = set(item["roles"])
            validate(item, roles)
            require(key == fingerprint(item) and key not in self.items, "条目重复或摘要不匹配。")
            previous = [v for v in self.items.values() if v["id"] == item["id"]]
            require(item["version"] == len(previous) + 1, "版本须从 1 开始连续递增。")
            if previous:
                require(all(previous[-1][k] == item[k] for k in ("topic", "category", "domain", "dialect")),
                        "同 ID 的主题、类别、域与方言不可变。")
            self.items[key] = item
            self.status[key] = "draft"
        elif action == "conflict":
            require(self.status.get(key) == "draft" and event["against"]
                    and event["against"] == self.collisions(self.items[key], day.isoformat()),
                    "冲突记录异常。")
            self.status[key] = "conflict"
            self.conflicts[key] = event["against"]
        else:
            require(action in ACTIONS and self.status.get(key) == ACTIONS[action][0],
                    "未知摘要或状态不允许该操作。")
            item = self.items[key]
            if action != "submit":
                require(event.get("decision") == f"{action} {item['id']} {item['version']} {key}"
                        and IDENTIFIER.fullmatch(event["actor"]) and IDENTIFIER.fullmatch(event["reference"]),
                        "缺少绑定本版本的人工审核依据。")
            if action in {"submit", "approve", "resolve"}:
                if not replay and item["category"] == "标准词根" and item["source_kind"] != "fictional":
                    from validators.word_roots import parse as parse_roots
                    try:
                        parse_roots(item["content"], key)
                    except ValueError:
                        raise KnowledgeError("标准词根结构或映射无效，请登记修订版。") from None
                require(item["expires"] >= day.isoformat(), "条目已过期。")
                if not replay:
                    require(set(item["roles"]) <= self.roles, "原角色已变化，需新版复核。")
                if action != "resolve":
                    require((item["domain"], item["dialect"], item["topic"]) not in self.blocked_topics(),
                            "该主题有冲突待澄清。")
                if not replay or event.get("format") == 2:
                    require(not self.collisions(item, day.isoformat()), "同域同引擎主题冲突或正文重复。")
                for other, v in self.items.items():
                    if other == key:
                        continue
                    if v["id"] == item["id"]:
                        require(v["version"] < item["version"] or self.status[other] in {"rejected", "draft"},
                                "不能回退旧版。")
                        require(self.status[other] != "pending" or v["expires"] < day.isoformat(),
                                "同一条目已有待审版本。")
                    elif (replay and not event.get("format") and self.status[other] in {"active", "pending"} and overlap(item, v)):
                        require(item["topic"] != v["topic"] and item["content"].strip() != v["content"].strip(),
                                "同域同引擎适用范围内主题冲突或正文重复。")
            if action == "approve":
                require(item["source_kind"] != "fictional", "虚构候选不可转为正式知识。")
                for old, v in self.items.items():
                    if v["id"] == item["id"] and self.status[old] == "active":
                        self.status[old] = "superseded"
            self.status[key] = ACTIONS[action][1]
        # 事件序列可重放。即使两次工作流检查之间争议已解除，也必须重审相关判断。
        if action in {"flag", "resolve", "retire", "conflict", "dismiss"}:
            marker = fingerprint(event)
            for affected in (key, *self.conflicts.get(key, ())):
                changed = self.items[affected]
                self.dispute_events[changed["domain"], changed["dialect"], changed["topic"]] = marker
        self.events.append(event)

    def select(self, role, domain, dialect, keyword=None):
        require(role in self.roles and domain and IDENTIFIER.fullmatch(domain)
                and dialect in ("spark", "hive"), "个人查询需要有效角色、业务域和方言。")
        blocked = self.blocked_topics()
        today = utc_day().isoformat()
        return {key: item for key, item in self.items.items()
                if self.status[key] == "active" and item["expires"] >= today
                and (domain, dialect, item["topic"]) not in blocked
                and role in item["roles"] and item["domain"] == domain and item["dialect"] == dialect
                and not self.collisions(item, today)
                and (not keyword or any(keyword.casefold() in item[k].casefold()
                                        for k in ("id", "topic", "category", "content", "source")))}

    def record(self, action, key, **details):
        if action == "register":
            details["roles_at_registration"] = sorted(self.roles)
        event = dict(format=2, action=action, time=now(), digest=key,
                     previous=fingerprint(self.events[-1]) if self.events else None, **details)
        self.apply(event)


def topic_key(domain, dialect, role, topic):
    return fingerprint([domain, dialect, role, topic])


def dependencies(book, domain, dialect, requested=None):
    """仅将范围摘要交接给业务流程。显式列表可先声明未登记的必要主题。"""
    validate_domain(domain)
    result = {}
    if requested is None:
        # 兼容旧 --personal 写法，创建时固定当时已有的适用主题。
        today = datetime.now(timezone.utc).date().isoformat()
        unresolved = book.unresolved_keys()
        pairs = [(role, item["topic"]) for key, item in book.items.items()
                 if item["domain"] == domain and item["dialect"] == dialect
                 and (key in unresolved or
                      (book.status[key] in {"active", "pending"} and item["expires"] >= today))
                 and item["source_kind"] != "fictional" for role in item["roles"] if role in book.roles]
    else:
        require(isinstance(requested, (list, tuple)) and requested, "请声明必要主题。")
        pairs = []
        for token in requested:
            role, sep, topic = token.partition(":")
            require(sep and role in book.roles and IDENTIFIER.fullmatch(topic), "必要主题须为有效的角色:主题。")
            pairs.append((role, topic))
    for role, topic in pairs:
        result.setdefault(role, set()).add(topic_key(domain, dialect, role, topic))
    require(result, "没有可绑定的个人主题，请明确必要主题或使用非个人需求。")
    return {role: sorted(values) for role, values in result.items()}


def binding(book, state, role, *, bound=None):
    """已失效的依赖不能从必需清单消失。未迁移的旧个人需求先人工重绑。"""
    needs = state.get("required_topics")
    if needs is None:
        return fingerprint(["legacy"]), True
    domain, dialect = state["domain"], state["dialect"]
    required = needs.get(role, [])
    available = {}
    if required:
        for key, item in book.select(role, domain, dialect).items():
            token = topic_key(domain, dialect, role, item["topic"])
            if token in required:
                available[token] = key
                if bound is not None:
                    bound[key] = item
    refs = [(topic, available.get(topic)) for topic in required]
    # 没有相关事件时保留旧版摘要，避免无关需求失效。
    markers = {topic_key(d, engine, role, topic): marker
               for (d, engine, topic), marker in book.dispute_events.items()
               if (d, engine) == (domain, dialect)}
    affected = [(topic, markers[topic]) for topic in required if topic in markers]
    return fingerprint([refs, affected] if affected else refs), any(key is None for _, key in refs)


def confirm_rebind(name, revision, previous, replacement, actor, reference):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "调整依赖需本机用户交互确认。")
    require(IDENTIFIER.fullmatch(actor) and IDENTIFIER.fullmatch(reference), "请提供审核人及依据代号。")
    token = fingerprint([name, revision, previous, replacement, actor, reference])
    decision = f"rebind {name} {revision} {token}"
    print("将替换完整必要主题清单。旧范围与新范围摘要", previous, replacement)
    if not replacement:
        print("将解除全部个人主题依赖。无有效个人词根将阻断个人设计和开发，安全要求仍然生效。")
    print("确认调整请逐字输入", decision)
    require(input("> ") == decision, "未确认调整依赖。")
    return token


def _receipt(events):
    return dict(count=len(events), digest=fingerprint(events))


def _valid_receipt(value):
    return (isinstance(value, dict) and value.keys() == {"count", "digest"}
            and type(value["count"]) is int and value["count"] >= 0
            and isinstance(value["digest"], str) and re.fullmatch("[0-9a-f]{64}", value["digest"]))


def _read(root):
    """调用者持有登记锁。先验证历史和未完成的写入，再向调用方返回可用版本。"""
    config = tomllib.loads(guard.check_path(root / "config/workflow.toml", boundary=root).read_text(encoding="utf-8"))
    book = Registry({stage["role"] for stage in config["stages"]})
    base = root / guard.PERSONAL
    path = base / "index/history.json"
    anchor = base / ".history-required"
    pending = base / ".history-pending"
    intent = json.loads(pending.read_bytes(), object_pairs_hook=distinct) if pending.exists() else None
    require(not pending.exists() or isinstance(intent, dict), "未完成的登记记录异常。")
    version = 1
    if path.exists():
        data = json.loads(path.read_bytes(), object_pairs_hook=distinct)
        events = data["events"]
        version = data.get("format", 1)
        require(type(version) is int and version in (1, 2) and isinstance(events, list) and events
                and data["digest"] == fingerprint(events), "登记历史摘要或格式异常。")
        if version == 2 or any("format" in e for e in events):
            require(version == 2 and anchor.exists(), "历史校验点缺失或格式异常。")
    elif intent is None:
        require(not anchor.exists() and not (base / ".registry.lock").exists()
                and not any(path.parent.iterdir()), "已有个人库历史缺失，请恢复受控备份。")
        return book
    else:
        events = []

    current = _receipt(events)
    if intent is not None:
        require(intent.keys() == {"format", "append", "prior", "target"}
                and type(intent["format"]) is int and intent["format"] == 1
                and _valid_receipt(intent["prior"]) and _valid_receipt(intent["target"])
                and isinstance(intent["append"], list) and intent["append"]
                and all(e.get("format") == 2 for e in intent["append"]), "未完成的登记缺少依据。")
        prior = intent["prior"]
        count = prior["count"]
        require(count <= len(events) and _receipt(events[:count]) == prior
                and current in (prior, intent["target"]), "未完成登记与历史不一致。")
        events = events[:count] + intent["append"]
        target = _receipt(events)
        require(target == intent["target"], "登记追加摘要异常。")
    receipt = None
    if anchor.exists():
        receipt = json.loads(anchor.read_bytes(), object_pairs_hook=distinct)
        require(_valid_receipt(receipt) and
                (receipt == current if intent is None else receipt in (prior, target)),
                "历史回退或校验点异常。")

    modern = False
    for event in events:
        fmt = event.get("format", 1)
        require(type(fmt) is int and fmt in (1, 2) and (not modern or fmt == 2),
                "不支持的事件版本或格式回退。")
        modern = fmt == 2
        book.apply(event, replay=True)
    if intent is not None:
        if receipt is None:
            require(version == 1 and current == prior, "首次登记恢复缺少依据。")
            atomic(anchor, encode(prior))
        if current != target:
            atomic(path, encode(dict(format=2, events=events, digest=target["digest"])))
        if receipt != target:
            atomic(anchor, encode(target))
        pending.unlink()
    book.saved_count = len(events)
    return book


def _persist(base, book):
    # 先保留已完成校验及人工确认的追加事件。中断后只能向前完成这一批。
    path = base / "index/history.json"
    anchor = base / ".history-required"
    pending = base / ".history-pending"
    prior = _receipt(book.events[:book.saved_count])
    target = _receipt(book.events)
    atomic(pending, encode(dict(format=1, prior=prior, target=target,
                                append=book.events[book.saved_count:])))
    if not anchor.exists():
        atomic(anchor, encode(prior))
    atomic(path, encode(dict(format=2, events=book.events, digest=target["digest"])))
    atomic(anchor, encode(target))
    pending.unlink()


FAILURES = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError, OverflowError, EOFError)


def load(root, *, hold=None):
    """普通读取立即释放。个人送审、批准、归档由调用方持锁到事件提交完毕。"""
    try:
        guard.check(root)
        with ExitStack() as local:
            owner = local if hold is None else hold
            owner.enter_context(locked(root / guard.PERSONAL, "registry-v2"))
            return _read(root)
    except WorkflowError:
        raise KnowledgeError("个人知识库正被使用或无法加锁，请稍后刷新重试。") from None
    except FAILURES:
        raise KnowledgeError("个人库隔离或历史校验失败，请在本机检查。") from None


def review(action, item, key):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "审核仅允许用户在本机交互终端确认。")
    print(encode(item).decode())
    expected = f"{action} {item['id']} {item['version']} {key}"
    print("请核实来源、内容、适用范围及影响。确认时逐字输入", expected)
    decision = input("> ")
    require(decision == expected, "未收到当前版本的明确确认。")
    return dict(decision=decision, actor=input("审核人代号 > "), reference=input("审核依据编号 > "))


def update(root, action, target):
    guard.check(root)
    base = root / guard.PERSONAL
    with locked(base, "registry-v2"):
        book = _read(root)
        if action in {"register", "extract"}:
            require(re.fullmatch(r"[a-zA-Z0-9_-]+\.(md|json|toml)", target), "仅允许本机 sources 下的文件名。")
            path = base / "sources" / target
            require(not guard.inspect_node(path), "需要普通材料文件。")
            keys = []
            for item in parse(path, action == "extract"):
                key = fingerprint(item)
                book.record("register", key, item=item)
                keys.append(key)
        else:
            require(target in book.items and book.status[target] == ACTIONS[action][0], "摘要或状态不匹配。")
            item = book.items[target]
            if action == "submit" and item["source_kind"] != "fictional":
                today = datetime.now(timezone.utc).date().isoformat()
                against = book.collisions(item, today)
                if against and item["expires"] >= today:
                    book.record("conflict", target, against=against)
                    _persist(base, book)
                    raise KnowledgeError("主题冲突已记录，暂停依赖。请在本机核对并人工澄清。")
            details = {} if action == "submit" else review(action, item, target)
            book.record(action, target, **details)
            keys = [target]
        _persist(base, book)
        return keys


def query_cli(root, role, domain, dialect, keyword):
    book = load(root)
    dialect = resolve_dialect(root, dialect)
    found = book.select(role, domain, dialect, keyword)
    if any(d == domain and engine == dialect for d, engine, _ in book.blocked_topics()):
        print("[待澄清] 当前域存在被暂停的主题。")
    print("personal 已生效匹配条数", len(found))
    for key in found:
        print(key)
    return 0


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    groups = parser.add_subparsers(dest="action", required=True)
    for action in ("register", "extract", *ACTIONS, "show", "list", "query"):
        sub = groups.add_parser(action)
        if action == "query":
            sub.add_argument("--role", required=True)
            sub.add_argument("--domain", required=True)
            sub.add_argument("--dialect", choices=("hive", "spark"))
            sub.add_argument("--keyword")
        elif action != "list":
            sub.add_argument("target", metavar="FILENAME" if action in {"register", "extract"} else "SHA256")
    args = parser.parse_args(argv)
    try:
        if args.action == "query":
            return query_cli(root, args.role, args.domain, args.dialect, args.keyword)
        if args.action in {"list", "show"}:
            book = load(root)
            if args.action == "show":
                require(sys.stdout.isatty(), "只允许在本机终端查阅详情。")
                item = book.items[args.target]
                print(encode(dict(scope="personal", item=item, status=book.status[args.target],
                                  expired=item["expires"] < datetime.now(timezone.utc).date().isoformat(),
                                  history=[e for e in book.events if e["digest"] == args.target])).decode())
            else:
                print("个人条目版本数", len(book.items))
                for key, item in book.items.items():
                    print(key, book.status[key], "已过期" if item["expires"] < datetime.now(timezone.utc).date().isoformat() else "")
        else:
            for key in update(root, args.action, args.target):
                print(args.action, key)
        return 0
    except KnowledgeError as exc:
        print("[阻断]", exc, file=sys.stderr)
    except FAILURES:
        print("[阻断] 请核对隔离、材料格式、日期和登记历史。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
