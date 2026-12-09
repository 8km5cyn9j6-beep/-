# 微信群 @我消息上下文提取脚本

这个小工具用于从 Chatlog 本地 API 读取微信群消息，筛出 `@我` 消息，并把每条 @ 消息前后的上下文追加到一个 txt 文件，方便直接在桌面打开查看。

脚本只负责读取和写文件，不负责发送微信，也不调用大模型。

## 运行前准备

1. 安装 Python 3.9 或更新版本。
2. 登录微信电脑版。
3. 启动 Chatlog，并确认 HTTP API 可访问，默认地址是：

```text
http://127.0.0.1:5030
```

4. 把 `mention_config.example.json` 复制为 `mention_config.json`。
5. 修改 `mention_config.json` 里的 `aliases`，填入自己会被 @ 的昵称、群昵称或英文名。

## 配置说明

```json
{
  "chatlog_base_url": "http://127.0.0.1:5030",
  "aliases": ["你的微信昵称"],
  "scan_all_groups": true,
  "scan_hours": 12,
  "context_before": 5,
  "context_after": 5,
  "max_messages_per_run": 80,
  "output_file": "~/Desktop/微信群@我汇总.txt",
  "incremental": false,
  "request_timeout_seconds": 15,
  "active_probe_timeout_seconds": 3,
  "detail_timeout_seconds": 8
}
```

- `chatlog_base_url`: Chatlog HTTP API 地址。
- `aliases`: @ 识别词。可以写多个，例如 `["张三", "San Zhang", "小张"]`。
- `scan_hours`: 每次扫描最近多少小时的消息。默认 12 小时，可随时改。
- `context_before`: 每条 @ 消息前面带多少条上下文。
- `context_after`: 每条 @ 消息后面带多少条上下文。
- `max_messages_per_run`: 单次最多输出多少条 @ 命中，避免文件过长。
- `output_file`: 有新 @ 消息时追加写入的 txt 文件。旧记录会保留。
- `incremental`: 默认 `false`，表示每次汇总扫描窗口内的 @ 消息；改成 `true` 后才按状态文件只输出新增 @。
- `active_probe_timeout_seconds`: 探测扫描窗口内活跃群的单群超时秒数。
- `detail_timeout_seconds`: 详细读取活跃群消息的单群超时秒数。

## 手动运行

在脚本所在目录运行：

```powershell
python export_wechat_mentions.py
```

输出含义：

```text
APPENDED_FILE: C:\Users\...\Desktop\微信群@我汇总.txt
```

表示发现新 @ 消息，并追加写入文件。

```text
NO_MENTIONS
```

表示没有新的 @ 消息。

```text
ERROR: Chatlog unavailable - ...
```

表示 Chatlog 没启动、端口不对、微信未登录，或 Chatlog API 返回异常。

## 临时修改扫描窗口

不改配置文件，临时扫最近 1 小时：

```powershell
python export_wechat_mentions.py --hours 1
```

只预览结果，不更新状态、不写 txt 文件：

```powershell
python export_wechat_mentions.py --hours 5 --dry-run
```

只测试前 30 个群，排查速度问题：

```powershell
python export_wechat_mentions.py --max-groups 30 --dry-run
```

## 扫描速度说明

Chatlog 目前不提供“扫描窗口内活跃群列表”，也不支持不指定群直接查询全部群消息。脚本会先对每个群做一次轻量探测：

```text
扫描窗口覆盖日期内消息 limit=1
```

只有扫描窗口内有消息的群，才会进入详细扫描和上下文提取。这样比对所有群拉完整消息快很多。

控制台会显示：

- 群总数
- 扫描窗口内活跃群数
- @ 命中数
- 探测失败/详细扫描失败的群数

## 给 Claw / WorkBuddy 使用（可选）

让 Claw / WorkBuddy 定时执行：

```powershell
cd "脚本所在目录"
python export_wechat_mentions.py
```

建议逻辑：

- stdout 是 `APPENDED_FILE:` 时，读取桌面的 `微信群@我汇总.txt`。
- stdout 是 `NO_MENTIONS` 时，不推送。
- stdout 以 `ERROR:` 开头时，按需要提示 Chatlog 异常。

## 增量状态

脚本会自动生成 `mention_state.json`，用于记录已经处理过的消息。

注意：

- 不要把 `mention_state.json` 发给别人。
- 不要随便删除 `mention_state.json`，否则可能重新输出最近窗口内的旧 @ 消息。
- 打包分发时只需要带脚本、说明和示例配置。

## 自检

```powershell
python export_wechat_mentions.py --self-test
```

看到下面输出即表示 @ 匹配和上下文渲染逻辑正常：

```text
SELF_TEST_OK
```

## 隐私提醒

脚本会读取微信群消息，并把命中的 @ 消息上下文写到本地 txt 文件。不要把生成的输出文件、状态文件、日志或个人配置上传到公共仓库，也不要发给无关人员。
