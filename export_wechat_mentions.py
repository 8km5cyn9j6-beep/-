#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Export incremental WeChat group mentions for WorkBuddy.

This script only reads Chatlog, filters messages that @ configured aliases, and
appends a WorkBuddy-friendly text report to a local .txt file. It does not send
messages or call an LLM.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_FILE = PROJECT_DIR / "mention_config.json"
DEFAULT_STATE_FILE = PROJECT_DIR / "mention_state.json"


class ChatlogError(RuntimeError):
    pass


@dataclass
class MessageItem:
    """One normalized chat message after parsing Chatlog's raw response."""

    timestamp: int
    time_text: str
    sender: str
    content: str
    key: str


@dataclass
class MentionBlock:
    """A matched @me message plus nearby messages from the same chatroom."""

    chatroom_id: str
    chatroom_name: str
    mention: MessageItem
    context: list[MessageItem]


@dataclass
class ScanStats:
    total_groups: int
    probed_groups: int
    active_groups: int
    detail_groups: int
    mention_count: int
    failed_probe_groups: list[str]
    failed_detail_groups: list[str]


def load_json_file(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise RuntimeError(f"无法读取 JSON 文件 {path}: {exc}") from exc


def save_json_file(path: Path, data: dict[str, Any]) -> None:
    # Atomic write keeps the state file usable even if the process is interrupted.
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def normalize_base_url(url: str) -> str:
    return url.rstrip("/")


def parse_time_to_ts(value: Any) -> int:
    if not value:
        return 0
    if isinstance(value, (int, float)):
        return int(value)

    text = str(value).strip()
    if not text:
        return 0

    candidates = [text]
    if text.endswith("Z"):
        candidates.append(text[:-1] + "+00:00")
    if "+08:00" in text:
        candidates.append(text.replace("+08:00", ""))

    for candidate in candidates:
        try:
            return int(datetime.fromisoformat(candidate).timestamp())
        except ValueError:
            pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return int(datetime.strptime(text, fmt).timestamp())
        except ValueError:
            pass

    return 0


def format_ts(ts: int, fallback: Any = "") -> str:
    if ts > 0:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    return str(fallback or "未知时间")


def api_get(base_url: str, endpoint: str, params: dict[str, Any] | None, timeout: int) -> Any:
    """Call Chatlog's local HTTP API and return decoded JSON."""

    url = f"{normalize_base_url(base_url)}{endpoint}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"

    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "WorkBuddyMentionDigest/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise ChatlogError(f"HTTP {exc.code} from {url}") from exc
    except urllib.error.URLError as exc:
        raise ChatlogError(f"{exc.reason} ({url})") from exc
    except Exception as exc:
        raise ChatlogError(f"{exc} ({url})") from exc

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise ChatlogError(f"Invalid JSON from {url}") from exc


def result_items(result: Any) -> list[Any]:
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        if isinstance(result.get("items"), list):
            return result["items"]
        if isinstance(result.get("data"), list):
            return result["data"]
    return []


def get_chatroom_id(chatroom: dict[str, Any]) -> str:
    # Chatlog versions differ on field casing, so support both old and new keys.
    return str(chatroom.get("name") or chatroom.get("Name") or chatroom.get("username") or chatroom.get("id") or "")


def get_chatroom_name(chatroom: dict[str, Any]) -> str:
    return str(
        chatroom.get("nickName")
        or chatroom.get("NickName")
        or chatroom.get("remark")
        or chatroom.get("Remark")
        or get_chatroom_id(chatroom)
    )


def get_messages(base_url: str, chatroom_id: str, start_ts: int, timeout: int) -> list[dict[str, Any]]:
    """Fetch messages for one group from the date containing start_ts through today."""

    start_dt = datetime.fromtimestamp(start_ts)
    params = {
        "time": f"{start_dt.strftime('%Y-%m-%d')}~{datetime.now().strftime('%Y-%m-%d')}",
        "talker": chatroom_id,
        "format": "json",
        "limit": 10000,
    }
    return [item for item in result_items(api_get(base_url, "/api/v1/chatlog", params, timeout)) if isinstance(item, dict)]


def has_messages_in_window(base_url: str, chatroom_id: str, start_ts: int, end_ts: int, timeout: int) -> bool:
    """Lightweight active-group probe: ask Chatlog for one message in the scan window dates."""

    start_day = datetime.fromtimestamp(start_ts).strftime("%Y-%m-%d")
    end_day = datetime.fromtimestamp(end_ts).strftime("%Y-%m-%d")
    params = {
        "time": f"{start_day}~{end_day}",
        "talker": chatroom_id,
        "format": "json",
        "limit": 1,
    }
    return bool(result_items(api_get(base_url, "/api/v1/chatlog", params, timeout)))


def message_content(msg: dict[str, Any]) -> str:
    """Convert common WeChat message types into text suitable for summarization."""

    content = msg.get("content") or ""
    msg_type = msg.get("type")
    contents = msg.get("contents")

    if msg_type == 49 and isinstance(contents, dict):
        title = contents.get("title") or ""
        return f"[文件] {title}".strip()
    if msg_type == 3:
        return "[图片]"
    if msg_type == 34:
        return "[语音]"
    if msg_type == 43:
        return "[视频]"
    if msg_type == 47:
        return "[表情]"
    if msg_type == 10000:
        return f"[系统消息] {content}".strip()
    if isinstance(contents, dict):
        title = contents.get("title")
        if title:
            return str(title)
    return str(content)


def build_mention_patterns(aliases: list[str]) -> list[re.Pattern[str]]:
    """Build @mention matchers such as @测试用户, @ 测试用户, and ＠测试用户."""

    patterns: list[re.Pattern[str]] = []
    for alias in aliases:
        alias = alias.strip()
        if not alias:
            continue
        escaped = re.escape(alias)
        patterns.append(re.compile(rf"[@＠]\s*{escaped}(?=$|\s|[\u3000,，。.!！?？:：;；、\]\)）])"))
    return patterns


def is_mention(content: str, patterns: list[re.Pattern[str]]) -> bool:
    if not content:
        return False
    return any(pattern.search(content) for pattern in patterns)


def message_key(msg: dict[str, Any], chatroom_id: str, timestamp: int, content: str) -> str:
    """Create a stable key used for incremental de-duplication."""

    for field in ("msgid", "msgId", "id", "MsgSvrID", "msgSvrId", "serverId"):
        value = msg.get(field)
        if value:
            return f"id:{value}"
    sender = msg.get("sender") or msg.get("senderName") or ""
    return f"fallback:{chatroom_id}:{timestamp}:{sender}:{content[:80]}"


def is_new_message(timestamp: int, key: str, group_state: dict[str, Any], scan_start_ts: int) -> bool:
    """Return whether this message is newer than the saved group state."""

    last_ts = int(group_state.get("last_msg_time") or 0)
    seen_at_last = set(group_state.get("seen_keys_at_last_time") or [])

    if last_ts <= 0:
        return timestamp >= scan_start_ts
    if timestamp > last_ts:
        return True
    if timestamp == last_ts and key not in seen_at_last:
        return True
    return False


def update_group_state(group_state: dict[str, Any], scanned_messages: list[tuple[int, str]]) -> dict[str, Any]:
    """Advance one group's state to the newest scanned timestamp."""

    if not scanned_messages:
        return group_state

    valid_messages = [(ts, key) for ts, key in scanned_messages if ts > 0]
    if not valid_messages:
        return group_state

    max_ts = max(ts for ts, _ in valid_messages)
    keys = sorted({key for ts, key in scanned_messages if ts == max_ts})
    return {
        "last_msg_time": max_ts,
        "last_msg_time_text": format_ts(max_ts),
        "seen_keys_at_last_time": keys,
    }


def msg_to_item(msg: dict[str, Any], chatroom_id: str) -> MessageItem:
    timestamp = parse_time_to_ts(msg.get("time") or msg.get("CreateTime") or msg.get("timestamp"))
    content = message_content(msg).strip()
    return MessageItem(
        timestamp=timestamp,
        time_text=format_ts(timestamp, msg.get("time")),
        sender=str(msg.get("senderName") or msg.get("sender") or "未知"),
        content=content,
        key=message_key(msg, chatroom_id, timestamp, content),
    )


def collect_mentions(
    config: dict[str, Any],
    state: dict[str, Any],
    scan_hours: float,
    max_groups: int | None = None,
) -> tuple[list[MentionBlock], dict[str, Any], bool, int, int, ScanStats]:
    """Probe active groups first, then scan only those groups in detail."""

    aliases = [str(item) for item in config.get("aliases", [])]
    patterns = build_mention_patterns(aliases)
    if not patterns:
        raise RuntimeError("mention_config.json 里的 aliases 不能为空")

    base_url = str(config.get("chatlog_base_url") or "http://127.0.0.1:5030")
    timeout = int(config.get("request_timeout_seconds") or 30)
    active_probe_timeout = int(config.get("active_probe_timeout_seconds") or 3)
    detail_timeout = int(config.get("detail_timeout_seconds") or 8)
    context_before = max(0, int(config.get("context_before") or 5))
    context_after = max(0, int(config.get("context_after") or 5))
    max_messages = int(config.get("max_messages_per_run") or 80)
    incremental = bool(config.get("incremental", False))
    scan_end_ts = int(datetime.now().timestamp())
    scan_start_ts = int((datetime.now() - timedelta(hours=scan_hours)).timestamp())

    chatrooms = api_get(base_url, "/api/v1/chatroom", {"format": "json"}, timeout)
    chatrooms = result_items(chatrooms)
    if not isinstance(chatrooms, list):
        raise ChatlogError("Unexpected /api/v1/chatroom response")
    if max_groups is not None and max_groups > 0:
        chatrooms = chatrooms[:max_groups]

    old_groups = state.get("groups") if isinstance(state.get("groups"), dict) else {}
    new_groups: dict[str, Any] = {}
    mention_blocks: list[MentionBlock] = []
    failed_probe_groups: list[str] = []
    failed_detail_groups: list[str] = []
    active_chatrooms: list[dict[str, Any]] = []
    truncated = False
    probed_count = 0
    detailed_scanned_count = 0

    for chatroom in chatrooms:
        if not isinstance(chatroom, dict):
            continue
        chatroom_id = get_chatroom_id(chatroom)
        if not chatroom_id:
            continue

        chatroom_name = get_chatroom_name(chatroom)
        probed_count += 1
        try:
            if has_messages_in_window(base_url, chatroom_id, scan_start_ts, scan_end_ts, active_probe_timeout):
                active_chatrooms.append(chatroom)
        except ChatlogError:
            failed_probe_groups.append(chatroom_name)

        if probed_count % 100 == 0:
            print(f"进度: 已探测 {probed_count}/{len(chatrooms)} 个群，窗口活跃 {len(active_chatrooms)} 个", file=sys.stderr)

    print(
        f"活跃群探测完成: 群总数 {len(chatrooms)}，窗口活跃 {len(active_chatrooms)}，探测失败 {len(failed_probe_groups)}",
        file=sys.stderr,
    )

    for chatroom in active_chatrooms:
        if len(mention_blocks) >= max_messages:
            truncated = True
            break

        if not isinstance(chatroom, dict):
            continue
        chatroom_id = get_chatroom_id(chatroom)
        if not chatroom_id:
            continue

        chatroom_name = get_chatroom_name(chatroom)
        group_state = old_groups.get(chatroom_id, {}) if isinstance(old_groups.get(chatroom_id), dict) else {}
        try:
            raw_messages = get_messages(base_url, chatroom_id, scan_start_ts, detail_timeout)
        except ChatlogError:
            failed_detail_groups.append(chatroom_name)
            continue

        messages = [
            msg_to_item(msg, chatroom_id)
            for msg in raw_messages
            if isinstance(msg, dict)
        ]
        # Chatlog's date range can include messages outside the hour window; trim here.
        messages = sorted(
            [item for item in messages if scan_start_ts <= item.timestamp <= scan_end_ts],
            key=lambda item: item.timestamp,
        )
        detailed_scanned_count += 1

        scanned: list[tuple[int, str]] = []
        for index, item in enumerate(messages):
            if len(mention_blocks) >= max_messages:
                truncated = True
                break

            if item.timestamp > 0:
                scanned.append((item.timestamp, item.key))

            if incremental and not is_new_message(item.timestamp, item.key, group_state, scan_start_ts):
                continue
            if not is_mention(item.content, patterns):
                continue

            # Slice context from the same group: N messages before, the @ message, N after.
            start_index = max(0, index - context_before)
            end_index = min(len(messages), index + context_after + 1)
            mention_blocks.append(
                MentionBlock(
                    chatroom_id=chatroom_id,
                    chatroom_name=chatroom_name,
                    mention=item,
                    context=messages[start_index:end_index],
                )
            )

        new_groups[chatroom_id] = update_group_state(group_state, scanned)
        if len(new_groups) % 20 == 0:
            print(f"进度: 已详细扫描活跃群 {len(new_groups)} 个，命中 @ {len(mention_blocks)} 条", file=sys.stderr)

    for chatroom_id, group_state in old_groups.items():
        if chatroom_id not in new_groups:
            new_groups[chatroom_id] = group_state

    stats = ScanStats(
        total_groups=len(chatrooms),
        probed_groups=probed_count,
        active_groups=len(active_chatrooms),
        detail_groups=detailed_scanned_count,
        mention_count=len(mention_blocks),
        failed_probe_groups=failed_probe_groups,
        failed_detail_groups=failed_detail_groups,
    )

    new_state = {
        "last_run": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "groups": new_groups,
    }
    return (
        sorted(mention_blocks, key=lambda item: (item.mention.timestamp, item.chatroom_name)),
        new_state,
        truncated,
        scan_start_ts,
        scan_end_ts,
        stats,
    )


def render_report(
    mention_blocks: list[MentionBlock],
    max_messages: int,
    truncated: bool,
    scan_start_ts: int,
    scan_end_ts: int,
    stats: ScanStats,
) -> str:
    """Render the plain text block that Claw/WorkBuddy will read and summarize."""

    grouped: dict[str, list[MentionBlock]] = defaultdict(list)
    for block in mention_blocks:
        grouped[block.chatroom_name].append(block)

    lines = [
        "=" * 70,
        "微信群 @我消息上下文材料",
        "=" * 70,
        f"运行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"扫描窗口: {format_ts(scan_start_ts)} ~ {format_ts(scan_end_ts)}",
        f"命中消息数: {len(mention_blocks)}",
        f"群总数: {stats.total_groups}",
        f"扫描窗口内活跃群: {stats.active_groups}",
        f"详细扫描群: {stats.detail_groups}",
        f"探测失败群: {len(stats.failed_probe_groups)}",
        f"详细扫描失败群: {len(stats.failed_detail_groups)}",
        "",
    ]

    if not mention_blocks:
        lines.extend(["未发现 @我 消息。", ""])
    else:
        for chatroom_name in sorted(grouped):
            lines.append(f"群聊: {chatroom_name}")
            for block_index, block in enumerate(grouped[chatroom_name], start=1):
                lines.append("")
                lines.append(f"@我消息 {block_index}:")
                for item in block.context:
                    content = item.content.replace("\r", " ").replace("\n", " ").strip()
                    marker = ">>> @我消息 " if item.key == block.mention.key else ""
                    lines.append(f"- {marker}[{item.time_text}] {item.sender}: {content}")
            lines.append("")

    if truncated:
        lines.append(f"提示: 本次输出已达到 max_messages_per_run={max_messages}，可能还有更多命中消息等待下次扫描。")

    if stats.failed_probe_groups:
        lines.append("")
        lines.append("探测失败群（可能漏扫）:")
        for name in stats.failed_probe_groups[:50]:
            lines.append(f"- {name}")
        if len(stats.failed_probe_groups) > 50:
            lines.append(f"- 另有 {len(stats.failed_probe_groups) - 50} 个探测失败群未列出")

    if stats.failed_detail_groups:
        lines.append("")
        lines.append("详细扫描失败群（可能漏扫）:")
        for name in stats.failed_detail_groups[:50]:
            lines.append(f"- {name}")
        if len(stats.failed_detail_groups) > 50:
            lines.append(f"- 另有 {len(stats.failed_detail_groups) - 50} 个详细扫描失败群未列出")

    return "\n".join(lines).rstrip()


def resolve_output_file(config: dict[str, Any], output_arg: str | None) -> Path:
    output_value = output_arg or str(config.get("output_file") or "@消息上下文记录.txt")
    output_value = str(Path(output_value).expanduser()) if output_value else output_value
    output_path = Path(output_value)
    if not output_path.is_absolute():
        output_path = PROJECT_DIR / output_path
    return output_path


def append_text_report(path: Path, text: str) -> None:
    """Append one report block so previous @ records are preserved."""

    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = "\n\n" if path.exists() and path.stat().st_size > 0 else ""
    with path.open("a", encoding="utf-8") as f:
        f.write(prefix)
        f.write(text.rstrip())
        f.write("\n")


def run_self_test() -> int:
    patterns = build_mention_patterns(["测试用户", "TestUser"])
    cases = [
        ("@测试用户 麻烦看下", True),
        ("@ 测试用户 麻烦看下", True),
        ("＠测试用户，处理一下", True),
        ("@TestUser please check", True),
        ("测试用户在群里说过", False),
        ("@测试用户2 麻烦看下", False),
    ]
    failed = []
    for content, expected in cases:
        actual = is_mention(content, patterns)
        if actual != expected:
            failed.append((content, expected, actual))

    context = [
        MessageItem(i, f"2026-06-02 10:0{i}:00", f"用户{i}", f"消息{i}", f"k{i}")
        for i in range(11)
    ]
    context[5] = MessageItem(5, "2026-06-02 10:05:00", "用户5", "@测试用户 麻烦看下", "k5")
    stats = ScanStats(
        total_groups=1,
        probed_groups=1,
        active_groups=1,
        detail_groups=1,
        mention_count=1,
        failed_probe_groups=[],
        failed_detail_groups=[],
    )
    report = render_report(
        [
            MentionBlock(
                chatroom_id="test@chatroom",
                chatroom_name="测试群",
                mention=context[5],
                context=context,
            )
        ],
        max_messages=80,
        truncated=False,
        scan_start_ts=1,
        scan_end_ts=11,
        stats=stats,
    )
    if ">>> @我消息 [2026-06-02 10:05:00] 用户5: @测试用户 麻烦看下" not in report:
        failed.append(("context marker", True, False))
    if report.count("- [") + report.count("- >>> @我消息 [") != 11:
        failed.append(("context line count", 11, report.count("- [") + report.count("- >>> @我消息 [")))

    if failed:
        print("SELF_TEST_FAILED")
        for content, expected, actual in failed:
            print(f"- {content!r}: expected={expected}, actual={actual}")
        return 1

    print("SELF_TEST_OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Export incremental WeChat @me messages for WorkBuddy.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_FILE), help="Path to mention_config.json")
    parser.add_argument("--state", default=str(DEFAULT_STATE_FILE), help="Path to mention_state.json")
    parser.add_argument("--hours", type=float, help="Scan window in hours; overrides mention_config.json scan_hours")
    parser.add_argument("--output", help="Text output file; overrides mention_config.json output_file")
    parser.add_argument("--max-groups", type=int, help="Only probe the first N groups; useful for speed tests")
    parser.add_argument("--dry-run", action="store_true", help="Do not update mention_state.json")
    parser.add_argument("--self-test", action="store_true", help="Run mention matcher tests without Chatlog")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    config_path = Path(args.config)
    state_path = Path(args.state)

    try:
        config = load_json_file(config_path, {})
        state = load_json_file(state_path, {"groups": {}})
        scan_hours = float(args.hours if args.hours is not None else config.get("scan_hours", 5))
        mention_blocks, new_state, truncated, scan_start_ts, scan_end_ts, stats = collect_mentions(
            config,
            state,
            scan_hours,
            args.max_groups,
        )
        max_messages = int(config.get("max_messages_per_run") or 80)
        report = render_report(mention_blocks, max_messages, truncated, scan_start_ts, scan_end_ts, stats)
        if not mention_blocks:
            print("NO_MENTIONS")
            output_path = resolve_output_file(config, args.output)
            if not args.dry_run:
                append_text_report(output_path, report)
                save_json_file(state_path, new_state)
            return 0

        output_path = resolve_output_file(config, args.output)
        if args.dry_run:
            print(report)
            return 0

        append_text_report(output_path, report)
        print(f"APPENDED_FILE: {output_path}")
        if not args.dry_run:
            save_json_file(state_path, new_state)
        return 0
    except ChatlogError as exc:
        print(f"ERROR: Chatlog unavailable - {exc}")
        return 2
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
