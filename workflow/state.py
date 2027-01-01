"""单需求互斥写入。原子提交的事件是恢复依据，state.json 是可重建副本。"""
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class WorkflowError(ValueError):
    pass


def ensure(condition, message):
    if not condition:
        raise WorkflowError(message)


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def locked(base, name):
    base.mkdir(parents=True, exist_ok=True)
    path = base / f".{name}.lock"
    ensure(not path.is_symlink(), "锁文件不能是链接")
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                if not handle.tell():
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WorkflowError("需求正在由其他进程处理或无法加锁，请稍后重试") from exc
        yield  # 关闭句柄时释放锁，崩溃退出后无需删除锁文件。


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def _check_ad_event(folder, state, action, details):
    """广告送审记录必须能从快照恢复，决定的版本号必须是 JSON 整数。"""
    if action in {"approve", "reject"}:
        decision = details["decision"]
        ensure(type(decision["version"]) is int
               and decision["version"] == state["stages"][details["stage"]]["version"],
               "演练决定的版本必须为当前整数版本")
    if action == "submit":
        from scripts.enterprise_guard import check_path
        item = state["stages"][details["stage"]]
        # 在生成修订号前核验最终事件引用，包含启动时已写入、送审时不会重新保存的依据。
        for digest in {v for group in ("inputs", "rules", "files") for v in item[group].values()}:
            ensure(isinstance(digest, str) and len(digest) == 64 and not set(digest) - set("0123456789abcdef"),
                   "演练快照摘要格式异常")
            blob = check_path(folder / "history/blobs" / digest, boundary=folder)
            ensure(hashlib.sha256(blob.read_bytes()).hexdigest() == digest, "演练送审快照损坏")


def commit(folder, state, action, *, checked_day=None, **details):
    if state.get("ad_demo"):
        _check_ad_event(folder, state, action, details)
    # 逻辑提交时刻只取一次。先核对知识有效日，再生成修订和归档记录。
    timestamp = now()
    if checked_day is not None:
        ensure(datetime.fromisoformat(timestamp).astimezone(timezone.utc).date() == checked_day,
               "个人知识校验跨越 UTC 日期，请刷新后重试")
    state["revision"] += 1
    state["updated_at"] = timestamp
    if action == "archive":
        state["archive"]["at"] = timestamp
    event = {"action": action, "details": details, "state": state}
    path = folder / "history" / f"{state['revision']:08d}.json"
    ensure(not path.exists(), "事件编号冲突")
    raw = encode(event)
    atomic(path, raw)
    atomic(folder / "state.json", encode(state))
    return raw


def records(folder):
    paths = sorted((folder / "history").glob("[0-9]*.json"))
    ensure(paths, "未发现工作流记录，请先建档，不要覆盖已有目录")
    for seq, path in enumerate(paths, 1):
        ensure(path.name == f"{seq:08d}.json" and not path.is_symlink(), "历史记录缺失或路径异常")
    return paths


def load(folder):
    paths = records(folder)
    state = json.loads(paths[-1].read_bytes())["state"]
    ensure(state["revision"] == len(paths) and state["id"] == folder.name, "需求编号或历史版本冲突")
    cache = folder / "state.json"
    ensure(not cache.is_symlink(), "状态缓存不能是链接")
    if not cache.exists() or cache.read_bytes() != encode(state):
        try:
            previous = json.loads(cache.read_bytes())
        except (FileNotFoundError, ValueError):
            previous = None
        if previous is not None:
            ensure(isinstance(previous, dict) and previous.get("revision", len(paths)) < len(paths),
                   "状态与历史冲突，请先人工核对，禁止自动覆盖")
            seq = previous["revision"]
            ensure(seq > 0 and previous == json.loads(paths[seq - 1].read_bytes())["state"],
                   "缓存不是已提交的历史版本")
        atomic(cache, encode(state))
    return state
