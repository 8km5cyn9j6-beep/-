#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the existing sync script for chatroom ids listed in chatroom_ids.txt."""

import importlib.util
import re
import sys
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = PROJECT_DIR / "wechat_chatlog_sync.py"


def load_chatroom_ids(path: Path) -> set[str]:
    ids: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue

        for item in re.split(r"[\s,;]+", line):
            item = item.strip()
            if item:
                ids.add(item)
    return ids


def get_chatroom_id(chatroom: dict) -> str:
    return chatroom.get("Name") or chatroom.get("username") or chatroom.get("id") or ""


def get_chatroom_name(chatroom: dict) -> str:
    return chatroom.get("NickName") or chatroom.get("Remark") or get_chatroom_id(chatroom)


def load_sync_module():
    spec = importlib.util.spec_from_file_location("wechat_chatlog_sync", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载脚本: {SCRIPT_PATH}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    id_file = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_DIR / "chatroom_ids.txt"
    wanted_ids = load_chatroom_ids(id_file)
    if not wanted_ids:
        print(f"未在 {id_file} 找到群聊 ID。")
        return 1

    module = load_sync_module()

    def get_chatrooms_by_txt_ids(self):
        self.logger.info(f"正在读取指定群聊 ID 文件: {id_file}")
        self.logger.info(f"本次指定群聊 ID 数: {len(wanted_ids)}")
        self.logger.info("正在获取群聊列表...")

        result = self._api_call("/api/v1/chatroom")
        if not result or not isinstance(result, list):
            self.logger.error("获取群聊列表失败或返回格式错误")
            return []

        self.logger.info(f"找到 {len(result)} 个群聊")

        matched = []
        matched_ids = set()
        for chatroom in result:
            chatroom_id = get_chatroom_id(chatroom)
            if chatroom_id in wanted_ids:
                matched.append(chatroom)
                matched_ids.add(chatroom_id)
                self.logger.info(f"已选择群聊: {get_chatroom_name(chatroom)} ({chatroom_id})")

        for missing_id in sorted(wanted_ids - matched_ids):
            self.logger.warn(f"未在 Chatlog 群聊列表中找到 ID: {missing_id}")

        self.sync_stats["chatrooms"] = len(matched)
        self.logger.info(f"按 ID 过滤后: {len(matched)} 个群聊")
        return matched

    module.WeChatSync.get_chatrooms = get_chatrooms_by_txt_ids
    sync = module.WeChatSync()
    sync.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
