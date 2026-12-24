"""Codex PreToolUse 辅助检查。只读标准输入，不回显命令或调用外部程序。"""
import json
import re
import sys

# 仅匹配常见的直接命令及组合命令，不尝试解释整个 Shell。
CLIENT = re.compile(
    r"""(?:^|[;&|\n(])\s*(?:(?:sudo|exec|command|env|call|&|\w+=\S+)\s+)*"""
    r"""(?:["'](?:[^\n"';|&]*[/\\])?|(?:[^\s"';|&]*[/\\])?)(?:spark-sql|spark-submit|hive|beeline|pyspark|"""
    r"""psql|mysql|sqlcmd|snowsql|trino)(?:\.(?:exe|cmd|bat|sh))?["']?(?=\s|$|[;&|])""",
    re.I,
)


def response(event):
    if event.get("hook_event_name") != "PreToolUse" or event.get("tool_name") != "Bash":
        return {}
    command = event["tool_input"]["command"]
    if not isinstance(command, str):
        raise ValueError
    if CLIENT.search(command):
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "AI 数仓处于离线模式，请用项目静态检查工具核对 SQL。"
        }}
    return {}


if __name__ == "__main__":
    try:
        print(json.dumps(response(json.load(sys.stdin.buffer))))
    except (ValueError, TypeError, KeyError, AttributeError):
        print("Invalid hook request", file=sys.stderr)
        sys.exit(2)
