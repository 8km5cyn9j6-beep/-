# Chatlog 微信聊天记录导出与 @我上下文提取工具

这是一个基于 [Chatlog](https://github.com/sjzar/chatlog) 本地 HTTP API 的 Python 工具集合，用于在本机读取微信聊天记录，并按需导出群聊文本、群聊文件或 `@我` 消息上下文。

> Chatlog 负责读取/解密本地微信数据库；本仓库不实现微信数据库解密，也不连接微信服务器。脚本只访问本机的 Chatlog HTTP API，并把结果保存到本地。

## 包含的工具

| 文件 | 用途 |
| --- | --- |
| `wechat_chatlog_sync.py` | 按群聊筛选条件，从 Chatlog 读取消息并复制本地微信文件、保存聊天记录 |
| `run_sync_by_chatroom_ids.py` | 按 `chatroom_ids.txt` 中的群聊 ID 运行文件同步脚本 |
| `export_wechat_mentions.py` | 提取最近窗口内 @指定昵称的消息及前后文 |
| `mention_config.example.json` | @消息提取工具的脱敏配置示例 |
| `run_export_mentions.bat` | @消息提取的普通启动脚本 |
| `run_export_mentions_debug.bat` | @消息提取的调试启动脚本 |

## 环境要求

- Windows
- Python 3.9 或更高版本
- 微信电脑版已登录，且本机存在对应聊天记录和已下载的文件
- Chatlog 已安装并运行，默认地址为 `http://127.0.0.1:5030`

请从 Chatlog 官方项目获取与当前微信版本匹配的发行版，并遵守其许可证和使用说明。本仓库不捆绑 Chatlog 源码、安装包或微信数据库密钥。

## 工具一：聊天记录与文件增量同步

编辑 `wechat_chatlog_sync.py` 顶部的配置区域：

```python
API_BASE_URL = "http://127.0.0.1:5030"
WECHAT_PATH = Path(r"C:\Users\<username>\Documents\WeChat Files\wxid_<account>")
BACKUP_BASE_PATH = Path(r"C:\Users\<username>\Documents\ChatlogBackups")
INCLUDE_KEYWORDS = []
EXCLUDE_KEYWORDS = []
```

如果 `INCLUDE_KEYWORDS` 为空，脚本会处理所有群聊；如果填写关键词，则只处理群名中包含关键词的群聊。建议先使用少量测试群验证结果和备份目录，再进行全量同步。

运行：

```powershell
python wechat_chatlog_sync.py
```

按群聊 ID 运行时，在脚本目录创建本地文件 `chatroom_ids.txt`，每行写一个群聊 ID，然后运行：

```powershell
python run_sync_by_chatroom_ids.py
```

`chatroom_ids.txt` 可能包含微信群聊标识，已被 `.gitignore` 排除，不要提交到公共仓库。

## 工具二：提取 @我 消息上下文

复制配置并修改昵称：

```powershell
Copy-Item mention_config.example.json mention_config.json
```

然后编辑 `mention_config.json` 中的 `aliases`，最后运行：

```powershell
python export_wechat_mentions.py
```

常用参数：

```powershell
# 扫描最近 1 小时
python export_wechat_mentions.py --hours 1

# 只预览，不写输出、不更新状态
python export_wechat_mentions.py --hours 5 --dry-run

# 运行自检，不需要启动 Chatlog
python export_wechat_mentions.py --self-test
```

## 隐私与合规

本工具可能处理聊天正文、群名称、昵称、微信 ID、文件名、时间戳和工作资料。使用前请确认你有权访问和处理相关数据，并遵守适用法律、单位制度、保密义务、微信规则以及 Chatlog 的许可证和使用说明。

不要提交以下内容：

- 微信聊天记录、截图、图片、视频、语音或附件
- 微信数据库、解密后的数据库和数据库密钥
- 包含真实群名、昵称、微信 ID、手机号或业务信息的示例


Chatlog 是独立的第三方项目。本项目不隶属于微信、腾讯或 Chatlog 官方。

## 免责声明

本项目按现状提供，不保证适配所有微信或 Chatlog 版本，也不保证导出结果完整。使用者应自行确认数据来源、处理权限和输出范围，并自行承担使用风险。
