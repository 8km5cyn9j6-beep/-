#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
微信每日同步脚本
自动从 MemoTrace API 获取群聊文件并保存到本地

功能：
1. 调用 API 获取群聊列表
2. 获取每个群聊的聊天记录
3. 提取文件类型消息
4. 从本地微信目录复制文件
5. 保留版本历史（时间戳命名）

运行方式：
- 手动: python wechat_daily_sync.py
- 定时: Windows 任务计划程序
"""

import os
import sys
import json
import hashlib
import shutil
import sqlite3
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set
import urllib.request
import urllib.error

# ==================== 配置区域 ====================
# 使用者需要根据自己的实际路径修改以下配置

# 【API 配置】Chatlog 的 HTTP API 地址，默认端口 5030
API_BASE_URL = "http://127.0.0.1:5030"

# 【微信数据路径】微信文件存储位置
# 查找方式：微信 → 设置 → 文件管理 → 查看文件位置
# 示例：C:\Users\<username>\Documents\WeChat Files\wxid_<account>
# Replace these placeholders with paths on the local machine before running.
WECHAT_PATH = Path(r"C:\Users\<username>\Documents\WeChat Files\wxid_<account>")
FILE_STORAGE_PATH = WECHAT_PATH / "FileStorage" / "File"

# 【备份路径】导出的文件和聊天记录保存位置
BACKUP_BASE_PATH = Path(r"C:\Users\<username>\Documents\ChatlogBackups")

# 【状态文件】记录同步进度，用于增量同步
# 删除此文件会重新全量同步
STATE_FILE = Path(__file__).parent / "wechat_sync_state.json"

# 【日志文件】记录运行日志
LOG_FILE = Path(__file__).parent / "wechat_sync.log"

# 【群聊过滤配置】
# 只同步包含以下关键词的群聊（为空列表则同步所有）
# 示例: ["投资", "工作", "项目"]
INCLUDE_KEYWORDS = []

# 排除包含以下关键词的群聊（优先级高于 INCLUDE）
# 示例: ["广告", "推广", "闲聊"]
EXCLUDE_KEYWORDS = []
# ==================================================


class Logger:
    """
    简单日志记录器
    功能：同时在控制台和文件记录日志，自动处理中文编码
    """

    def __init__(self, log_file: Path):
        self.log_file = log_file
        self._ensure_utf8()

    def _ensure_utf8(self):
        """确保控制台使用 UTF-8 编码"""
        if sys.platform == 'win32':
            import io
            # 只在标准文件流且有 buffer 属性时重编码（兼容 Jupyter/IPython）
            if hasattr(sys.stdout, 'buffer') and hasattr(sys.stderr, 'buffer'):
                sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
                sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    def log(self, message: str, level: str = "INFO"):
        """记录日志"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_line = f"[{timestamp}] [{level}] {message}"
        print(log_line)
        try:
            with open(self.log_file, 'a', encoding='utf-8') as f:
                f.write(log_line + '\n')
        except:
            pass

    def info(self, message: str):
        self.log(message, "INFO")

    def warn(self, message: str):
        self.log(message, "WARN")

    def error(self, message: str):
        self.log(message, "ERROR")


class WeChatSync:
    """
    微信文件同步器
    核心功能：
    1. 从 Chatlog API 获取群聊列表和消息
    2. 导出聊天记录为 txt 文件
    3. 从本地复制文件到备份目录
    4. 支持增量同步（只同步新增内容）
    """

    def __init__(self):
        # 初始化日志记录器
        self.logger = Logger(LOG_FILE)
        # 加载同步状态（用于增量同步）
        self.state = self._load_state()
        # 今日日期（用于文件命名）
        self.today = datetime.now().strftime("%Y-%m-%d")
        # 同步统计信息
        self.sync_stats = {
            "chatrooms": 0,        # 处理的群聊数
            "files_found": 0,      # 发现的文件数
            "files_copied": 0,     # 成功复制的文件数
            "files_skipped": 0,    # 跳过的重复文件数
            "files_missing": 0     # 本地缺失的文件数
        }

    def _load_state(self) -> dict:
        """
        加载同步状态
        作用：读取上次同步的记录，用于实现增量同步
        如果不存在则返回初始状态（首次运行时会全量同步）
        """
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                self.logger.warn(f"加载状态文件失败: {e}，将创建新状态")
        return {
            "last_sync": None,
            "synced_files": {},  # {md5: {filename, chatroom, timestamp}}
            "chatroom_last_msg_time": {}  # {chatroom_id: last_msg_timestamp}
        }

    def _save_state(self):
        """保存同步状态"""
        self.state["last_sync"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(STATE_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.logger.error(f"保存状态文件失败: {e}")

    def _calc_md5(self, file_path: Path) -> str:
        """计算文件 MD5"""
        try:
            with open(file_path, 'rb') as f:
                return hashlib.md5(f.read()).hexdigest()
        except:
            return ""

    def _api_call(self, endpoint: str, params: dict = None) -> Optional[dict]:
        """调用 MemoTrace API"""
        url = f"{API_BASE_URL}{endpoint}"
        if params:
            from urllib.parse import urlencode
            url = f"{url}?{urlencode(params)}"

        try:
            req = urllib.request.Request(url, headers={
                'Accept': 'application/json',
                'User-Agent': 'WeChatSync/1.0'
            })
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read().decode('utf-8')

                # 尝试解析 JSON
                try:
                    return json.loads(data)
                except json.JSONDecodeError:
                    pass

                # 尝试解析 CSV
                if data.strip().startswith('Name,') or ',' in data.split('\n')[0]:
                    return self._parse_csv(data)

                return data

        except urllib.error.URLError as e:
            self.logger.error(f"API 调用失败: {url} - {e}")
            return None
        except Exception as e:
            self.logger.error(f"API 错误: {url} - {e}")
            return None

    def _parse_csv(self, csv_text: str) -> List[dict]:
        """解析 CSV 文本为字典列表"""
        lines = csv_text.strip().split('\n')
        if not lines:
            return []

        headers = lines[0].split(',')
        results = []

        for line in lines[1:]:
            if not line.strip():
                continue
            values = line.split(',')
            row = {}
            for i, header in enumerate(headers):
                row[header] = values[i] if i < len(values) else ''
            results.append(row)

        return results

    def _filter_chatrooms(self, chatrooms: List[dict]) -> List[dict]:
        """
        根据关键词过滤群聊
        - INCLUDE_KEYWORDS: 只保留包含这些关键词的群聊（空列表表示不过滤）
        - EXCLUDE_KEYWORDS: 排除包含这些关键词的群聊
        """
        if not chatrooms:
            return []

        filtered = []
        excluded_count = 0

        for chatroom in chatrooms:
            # 获取群聊名称
            name = chatroom.get('NickName') or chatroom.get('Remark') or ''

            # 首先检查排除关键词（优先级更高）
            should_exclude = False
            for keyword in EXCLUDE_KEYWORDS:
                if keyword and keyword in name:
                    should_exclude = True
                    break

            if should_exclude:
                excluded_count += 1
                continue

            # 然后检查包含关键词
            if INCLUDE_KEYWORDS:
                should_include = False
                for keyword in INCLUDE_KEYWORDS:
                    if keyword and keyword in name:
                        should_include = True
                        break
                if should_include:
                    filtered.append(chatroom)
                else:
                    excluded_count += 1
            else:
                # 没有设置包含关键词，保留所有
                filtered.append(chatroom)

        if INCLUDE_KEYWORDS or EXCLUDE_KEYWORDS:
            self.logger.info(f"过滤后: {len(filtered)} 个群聊，跳过 {excluded_count} 个群聊")

        return filtered

    def get_chatrooms(self) -> List[dict]:
        """获取群聊列表"""
        self.logger.info("正在获取群聊列表...")
        result = self._api_call("/api/v1/chatroom")

        if not result or not isinstance(result, list):
            self.logger.error("获取群聊列表失败或返回格式错误")
            return []

        self.logger.info(f"找到 {len(result)} 个群聊")

        # 应用过滤
        filtered_result = self._filter_chatrooms(result)
        self.sync_stats["chatrooms"] = len(filtered_result)

        return filtered_result

    def get_chatroom_messages(self, chatroom_id: str, start_time: int = None) -> List[dict]:
        """
        获取群聊消息
        使用 /api/v1/chatlog API
        """
        # 构建时间范围
        if start_time:
            start_dt = datetime.fromtimestamp(start_time)
            start_str = start_dt.strftime('%Y-%m-%d')
        else:
            start_str = '2020-01-01'  # 从较早时间开始

        end_dt = datetime.now()
        end_str = end_dt.strftime('%Y-%m-%d')
        time_range = f"{start_str}~{end_str}"

        params = {
            'time': time_range,
            'talker': chatroom_id,
            'format': 'json',
            'limit': 10000  # 较大的限制以获取所有消息
        }

        result = self._api_call("/api/v1/chatlog", params)

        if isinstance(result, list):
            return result
        elif isinstance(result, dict) and 'data' in result:
            return result['data']

        return []

    def parse_file_message(self, msg: dict) -> Optional[dict]:
        """
        解析文件类型消息
        微信文件消息 Type=49, subType=6 表示普通文件, subType=19 表示转发的群聊消息
        Chatlog 4.0 API: 文件信息在 'contents' 字段（title 是文件名）
        返回：包含 filename, md5, timestamp, sender 等信息的字典，如果不是文件消息则返回 None
        """
        msg_type = msg.get('type')
        if msg_type != 49:
            return None

        # Chatlog 4.0: 文件信息在 'contents' 字段
        contents = msg.get('contents', {})
        if contents and isinstance(contents, dict):
            # 从 contents 提取文件信息
            filename = contents.get('title', '')
            if filename:
                file_info = {
                    'filename': filename,
                    'md5': contents.get('md5', '')
                }
            else:
                return None
        else:
            # 尝试从 content 字段解析（兼容旧版本）
            content = msg.get('content', '')
            if not content:
                return None
            file_info = self._extract_file_info(content)
            if not file_info:
                return None

        # 解析 ISO 格式时间
        time_str = msg.get('time', '')
        if time_str:
            try:
                # 处理 ISO 格式: 2024-01-08T12:40:19+08:00
                dt = datetime.fromisoformat(time_str.replace('+08:00', ''))
                file_info['timestamp'] = int(dt.timestamp())
                file_info['datetime'] = dt.strftime('%Y-%m-%d %H:%M:%S')
                file_info['date'] = dt.strftime('%Y-%m-%d')
            except:
                file_info['timestamp'] = 0
                file_info['datetime'] = '未知时间'
                file_info['date'] = '未知日期'

        # 获取发送者
        file_info['sender'] = msg.get('sender', '')
        file_info['sender_name'] = msg.get('senderName', '')

        return file_info

    def _extract_file_info(self, content: str) -> Optional[dict]:
        """从消息内容中提取文件信息"""
        if not content or '<appmsg' not in content:
            return None

        try:
            import xml.etree.ElementTree as ET
            root = ET.fromstring(content)

            file_info = {}

            # 文件名
            title = root.find('.//title')
            if title is not None and title.text:
                file_info['filename'] = title.text.strip()
            else:
                # 尝试正则匹配
                title_match = re.search(r'<title>([^<]+)</title>', content)
                if title_match:
                    file_info['filename'] = title_match.group(1).strip()
                else:
                    return None

            # 文件大小
            des = root.find('.//des')
            if des is not None and des.text:
                file_info['filesize'] = des.text

            # 附件 ID（用于查找本地文件）
            attach = root.find('.//attach')
            if attach is not None:
                attach_id = attach.get('id', '')
                if attach_id:
                    file_info['attach_id'] = attach_id

            # 文件类型
            fileext = root.find('.//fileext')
            if fileext is not None and fileext.text:
                file_info['fileext'] = fileext.text

            return file_info

        except Exception as e:
            # XML 解析失败，尝试正则
            title_match = re.search(r'<title>([^<]+)</title>', content)
            if title_match:
                return {'filename': title_match.group(1).strip()}
            return None

    def find_local_file(self, filename: str) -> Optional[Path]:
        """
        在本地微信文件目录中查找文件
        搜索路径：微信 FileStorage（微信默认存储位置，按月分文件夹）
        返回：文件的完整路径，如果找不到则返回 None
        说明：微信文件需点击打开后才会下载到本地，否则找不到
        """
        if not filename:
            return None

        # 搜索主路径
        if FILE_STORAGE_PATH.exists():
            for month_dir in FILE_STORAGE_PATH.iterdir():
                if month_dir.is_dir():
                    target_file = month_dir / filename
                    if target_file.exists():
                        return target_file

        return None

    def generate_versioned_filename(self, original_name: str, timestamp: int) -> str:
        """
        生成带时间戳的版本文件名
        格式: 文件名_YYYYMMDD_HHMMSS.ext
        """
        # 分离文件名和扩展名
        name_parts = original_name.rsplit('.', 1)
        if len(name_parts) == 2:
            base_name, ext = name_parts
        else:
            base_name = original_name
            ext = ''

        # 生成时间戳
        dt = datetime.fromtimestamp(timestamp)
        time_str = dt.strftime('%Y%m%d_%H%M%S')

        # 组合新文件名
        if ext:
            return f"{base_name}_{time_str}.{ext}"
        else:
            return f"{base_name}_{time_str}"

    def copy_with_permission(self, src: Path, dest: Path):
        """复制文件，处理只读权限"""
        import stat
        if dest.exists():
            current_mode = dest.stat().st_mode
            if not current_mode & stat.S_IWRITE:
                dest.chmod(current_mode | stat.S_IWRITE)
        shutil.copy2(src, dest)

    def export_chat_history(self, chatroom_id: str, safe_folder_name: str, messages: List[dict], is_incremental: bool = False):
        """
        导出聊天记录到 txt 文件
        全量模式：创建新文件，包含头部信息（群聊名、导出时间、消息总数）
        增量模式：在现有文件末尾追加新消息，添加分隔线和更新时间
        格式: [2026-04-28 11:14:12] 用户名: 消息内容
        文件命名: 聊天记录_{群聊名}_{日期}.txt
        """
        if not messages:
            return

        # 创建备份目录
        backup_dir = BACKUP_BASE_PATH / safe_folder_name
        backup_dir.mkdir(parents=True, exist_ok=True)

        # 生成文件名: 聊天记录_群聊名_YYYYMMDD.txt
        filename = f"聊天记录_{safe_folder_name}_{self.today}.txt"
        history_file = backup_dir / filename

        # 检查是否已存在（增量模式）
        file_exists = history_file.exists()
        mode = 'a' if (is_incremental and file_exists) else 'w'

        if is_incremental and file_exists:
            self.logger.info(f"  正在追加聊天记录到: {filename} ({len(messages)} 条新消息)")
        else:
            self.logger.info(f"  正在导出聊天记录到: {filename}")

        try:
            with open(history_file, mode, encoding='utf-8') as f:
                # 只有在新建文件时才写入头部信息
                if mode == 'w':
                    f.write(f"群聊: {safe_folder_name}\n")
                    f.write(f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"消息总数: {len(messages)}\n")
                    f.write("=" * 70 + "\n\n")
                else:
                    # 追加模式：添加分隔线和更新时间
                    f.write(f"\n\n{'=' * 70}\n")
                    f.write(f"[增量更新] 时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"新增消息数: {len(messages)}\n")
                    f.write("=" * 70 + "\n\n")
                f.write("=" * 70 + "\n\n")

                for msg in messages:
                    # 解析时间
                    time_str = msg.get('time', '')
                    if time_str:
                        try:
                            dt = datetime.fromisoformat(time_str.replace('+08:00', ''))
                            formatted_time = dt.strftime('%Y-%m-%d %H:%M:%S')
                        except:
                            formatted_time = time_str
                    else:
                        formatted_time = '未知时间'

                    # 发送者
                    sender = msg.get('senderName', '') or msg.get('sender', '未知')

                    # 消息内容
                    content = msg.get('content', '')
                    msg_type = msg.get('type', '')

                    # 根据消息类型处理内容
                    if msg_type == 49:
                        # 文件消息 - Chatlog 4.0 使用 contents 字段
                        contents = msg.get('contents', {})
                        if contents and isinstance(contents, dict):
                            filename = contents.get('title', '')
                            if filename:
                                display_content = f"[文件] {filename}"
                            else:
                                display_content = "[文件]"
                        elif content and '<appmsg' in content:
                            # 兼容旧版本
                            file_info = self._extract_file_info(content)
                            if file_info:
                                display_content = f"[文件] {file_info.get('filename', '')}"
                            else:
                                display_content = "[文件]"
                        else:
                            display_content = "[文件]"
                    elif msg_type == 3:
                        display_content = "[图片]"
                    elif msg_type == 34:
                        display_content = "[语音]"
                    elif msg_type == 43:
                        display_content = "[视频]"
                    elif msg_type == 47:
                        display_content = "[表情]"
                    elif msg_type == 10000:
                        display_content = f"[系统消息] {content}"
                    else:
                        display_content = content

                    # 写入一行
                    f.write(f"[{formatted_time}] {sender}: {display_content}\n")

            self.logger.info(f"  ✓ 聊天记录已导出: {filename}")

        except Exception as e:
            self.logger.error(f"  ✗ 导出聊天记录失败: {e}")

    def _sanitize_folder_name(self, name: str) -> str:
        """清理文件夹名称，移除 Windows 不允许的字符"""
        # 防御 None 或空值
        if not name:
            name = "未知群聊"
        # Windows 不允许的字符: \ / : * ? " < > |
        invalid_chars = '\\/:*?"<>|'
        for char in invalid_chars:
            name = name.replace(char, '_')
        return name.strip()

    def sync_chatroom_files(self, chatroom: dict, is_first_run: bool = False) -> dict:
        """
        同步单个群聊的文件和聊天记录
        返回统计信息
        """
        # CSV 字段: Name, Remark, NickName, Owner, UserCount
        chatroom_id = chatroom.get('Name') or chatroom.get('username') or chatroom.get('id')
        chatroom_name = chatroom.get('NickName') or chatroom.get('Remark') or chatroom_id
        # 清理文件夹名称
        safe_folder_name = self._sanitize_folder_name(chatroom_name)

        self.logger.info(f"\n正在处理群聊: {chatroom_name}")

        stats = {
            "found": 0,
            "copied": 0,
            "skipped": 0,
            "missing": 0
        }

        # 此日志已被上方的增量/全量模式日志替代

        # 确定同步起始时间（增量模式）
        start_time = self.state.get("chatroom_last_msg_time", {}).get(chatroom_id)

        if start_time:
            self.logger.info(f"  增量模式：从 {datetime.fromtimestamp(start_time).strftime('%Y-%m-%d %H:%M')} 开始同步新消息")
        else:
            self.logger.info("  全量模式：同步所有历史消息")

        # 获取消息 - 增量模式：只获取上次同步后的新消息
        messages = self.get_chatroom_messages(chatroom_id, start_time)
        if not messages:
            self.logger.info("  没有消息")
            return stats

        self.logger.info(f"  获取到 {len(messages)} 条消息")

        # 导出聊天记录到txt（增量模式）
        is_incremental = start_time is not None
        self.export_chat_history(chatroom_id, safe_folder_name, messages, is_incremental)

        # 提取文件消息
        file_messages = []

        for msg in messages:
            file_info = self.parse_file_message(msg)
            if file_info:
                file_messages.append(file_info)

        if not file_messages:
            self.logger.info("  没有文件消息")
            return stats

        self.logger.info(f"  找到 {len(file_messages)} 个文件消息")
        stats["found"] = len(file_messages)

        # 创建备份目录
        backup_dir = BACKUP_BASE_PATH / safe_folder_name
        backup_dir.mkdir(parents=True, exist_ok=True)

        # 文件清单（记录本次同步的文件）
        file_manifest = []

        # 处理每个文件
        for file_info in file_messages:
            filename = file_info.get('filename')
            timestamp = file_info.get('timestamp', 0)

            if not filename:
                continue

            # 查找本地文件
            local_file = self.find_local_file(filename)

            if not local_file:
                self.logger.warn(f"  未找到本地文件: {filename}")
                stats["missing"] += 1
                continue

            # 计算 MD5
            file_md5 = self._calc_md5(local_file)

            # 检查是否已在当前群聊同步过（按群聊去重，不同群聊保留副本）
            already_synced = False
            for synced_md5, synced_info in self.state.get("synced_files", {}).items():
                if synced_md5 == file_md5 and synced_info.get("chatroom") == safe_folder_name:
                    already_synced = True
                    break

            if already_synced:
                self.logger.info(f"  跳过重复文件: {filename}")
                stats["skipped"] += 1
                continue

            # 生成版本化文件名
            versioned_name = self.generate_versioned_filename(filename, timestamp)
            dest_file = backup_dir / versioned_name

            # 处理文件名冲突（同一秒内多个文件）
            counter = 1
            original_dest = dest_file
            while dest_file.exists():
                name_parts = versioned_name.rsplit('.', 1)
                if len(name_parts) == 2:
                    new_name = f"{name_parts[0]}_{counter}.{name_parts[1]}"
                else:
                    new_name = f"{versioned_name}_{counter}"
                dest_file = backup_dir / new_name
                counter += 1

            # 复制文件
            try:
                self.copy_with_permission(local_file, dest_file)
                self.logger.info(f"  ✓ 已复制: {filename} -> {dest_file.name}")
                stats["copied"] += 1

                # 记录到状态
                self.state["synced_files"][file_md5] = {
                    "original_name": filename,
                    "versioned_name": dest_file.name,
                    "chatroom": chatroom_name,
                    "timestamp": timestamp,
                    "datetime": file_info.get('datetime'),
                    "md5": file_md5,
                    "path": str(dest_file)
                }

                # 添加到清单
                file_manifest.append({
                    "original_name": filename,
                    "versioned_name": dest_file.name,
                    "datetime": file_info.get('datetime'),
                    "sender": file_info.get('sender'),
                    "md5": file_md5
                })

            except Exception as e:
                self.logger.error(f"  ✗ 复制失败: {filename} - {e}")

        # 保存文件清单
        if file_manifest:
            manifest_file = backup_dir / f"_manifest_{self.today}.json"
            try:
                with open(manifest_file, 'w', encoding='utf-8') as f:
                    json.dump(file_manifest, f, ensure_ascii=False, indent=2)
            except Exception as e:
                self.logger.warn(f"  保存清单失败: {e}")

        # 更新最后消息时间（用于增量同步）
        max_timestamp = 0
        for msg in messages:
            time_str = msg.get('time', '')
            if time_str:
                try:
                    dt = datetime.fromisoformat(time_str.replace('+08:00', ''))
                    ts = int(dt.timestamp())
                    if ts > max_timestamp:
                        max_timestamp = ts
                except:
                    pass

        if max_timestamp > 0:
            if "chatroom_last_msg_time" not in self.state:
                self.state["chatroom_last_msg_time"] = {}
            self.state["chatroom_last_msg_time"][chatroom_id] = max_timestamp

        return stats

    def run(self):
        """
        运行同步任务（主入口）
        流程：
        1. 加载上次同步状态
        2. 获取所有群聊列表
        3. 逐个群聊同步（聊天记录 + 文件）
        4. 保存同步状态（用于下次增量同步）
        5. 输出统计信息
        """
        self.logger.info("=" * 70)
        self.logger.info("微信每日同步任务开始")
        self.logger.info("=" * 70)
        self.logger.info(f"当前日期: {self.today}")
        self.logger.info(f"上次同步: {self.state.get('last_sync', '无')}")

        # 检查是否是首次运行
        is_first_run = self.state.get("last_sync") is None

        # 确保备份目录存在
        BACKUP_BASE_PATH.mkdir(parents=True, exist_ok=True)

        # 获取群聊列表
        chatrooms = self.get_chatrooms()
        if not chatrooms:
            self.logger.error("没有获取到群聊列表，任务终止")
            return

        # 同步所有群聊
        total_stats = {
            "found": 0,
            "copied": 0,
            "skipped": 0,
            "missing": 0
        }

        # 同步所有群聊
        for chatroom in chatrooms:
            stats = self.sync_chatroom_files(chatroom, is_first_run)
            total_stats["found"] += stats["found"]
            total_stats["copied"] += stats["copied"]
            total_stats["skipped"] += stats["skipped"]
            total_stats["missing"] += stats["missing"]

        # 保存状态
        self._save_state()

        # 输出统计
        self.logger.info("\n" + "=" * 70)
        self.logger.info("同步任务完成")
        self.logger.info("=" * 70)
        self.logger.info(f"统计:")
        self.logger.info(f"  - 处理群聊: {len(chatrooms)} 个")
        self.logger.info(f"  - 发现文件: {total_stats['found']} 个")
        self.logger.info(f"  - 成功复制: {total_stats['copied']} 个")
        self.logger.info(f"  - 跳过重复: {total_stats['skipped']} 个")
        self.logger.info(f"  - 本地缺失: {total_stats['missing']} 个")
        self.logger.info(f"备份位置: {BACKUP_BASE_PATH}")
        self.logger.info("=" * 70)

        # 更新统计
        self.sync_stats["files_found"] = total_stats["found"]
        self.sync_stats["files_copied"] = total_stats["copied"]
        self.sync_stats["files_skipped"] = total_stats["skipped"]
        self.sync_stats["files_missing"] = total_stats["missing"]


def main():
    sync = WeChatSync()
    sync.run()


if __name__ == "__main__":
    main()
