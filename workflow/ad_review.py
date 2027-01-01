"""虚构广告独立质检的上游版本兼容与问题证据约束。"""
import json

from . import artifacts
from .ad_development import UPGRADE
from .state import ensure


# 仅接受完整的设计期或开发期文件对迁移至本次质检版本。其他规则逐项等值。
REVIEW = {
    "workflow/engine.py": "5b6fade5687405285a436a0a50bed6c4795be087ca02fc37d017334cdc37d146",
    "workflow/artifacts.py": "d8d78e701a90406de7571d9cf60f76f5c35c21dc3c25e8c3bd1492f93a1b7cd7",
}


def compatible_upstream(stage, previous, current):
    versions = {"model_design": (0, 1), "model_development": (1,)}
    return (any(all(previous.get(k) == pair[i] for k, pair in UPGRADE.items())
                for i in versions.get(stage, ()))
            and previous | REVIEW == artifacts.manifest(current))


def check_issues(data):
    """通用交付检查已验证数组、等级、状态，并阻断未解决的 block。"""
    def unique(pairs):
        obj = dict(pairs)
        ensure(len(obj) == len(pairs), "质检问题存在重复键")
        return obj

    for issue in json.loads(data.decode("utf-8"), object_pairs_hook=unique):
        for key in ("rule", "location", "evidence", "impact", "retest"):
            ensure(isinstance(issue.get(key), str) and issue[key].strip(), f"质检缺少有效证据字段 {key}")
        ensure(issue.get("target") in ("requirement_analysis", "model_design", "model_development"),
               "质检问题需定位返工阶段")
