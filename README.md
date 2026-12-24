# WeChat Hub

> Context is all you need.

## 为什么做这个项目

AI Agent 能做多少事，取决于它能获得多少相关上下文。我们每天在聊天中讨论想法、作出决定、发送文件、答应他人做事。过了一段时间，这些信息仍在聊天记录里，却很难在需要的时候被找回，也很难交给自己选择的 Agent 使用。

**Context is all you need** 是这个仓库的出发点。我希望每个人都能把自己有权使用的聊天记录整理成由自己掌控的上下文，保存在自己的设备或服务器上，并在授权范围内提供给自己的 AI 工具。换电脑、换 Agent，个人上下文也应当可以迁移和继续使用。

WeChat Hub 从微信聊天开始，建设这条由用户控制的数据通路。当前代码提供可读记录和附件的增量同步、自托管存储及查询基础。它还不能直接从微信客户端持续采集或解密消息，使用要求见下文。这里会持续区分项目想实现的愿景和已经可以运行的功能。

**将已导出的微信聊天记录和附件自动同步到自己的 Mac 或服务器。**

WeChat Hub 默认每 5 分钟检查一次指定文件夹，只传输新增或变更的消息和附件。图片、语音、视频、表情和文件都按原样保存。安装完成后，可以关闭 Codex 或 Antigravity。

**当前通用安装流程需要一个可读的导出目录。** 如果你只有微信客户端或加密备份，还不能直接使用。程序不读取微信客户端，也不解密消息。只有其他工具持续更新导出目录，Hub 才能收到新消息。

[用一句话安装](#用一句话安装) · [Mac 设置](#mac-需要开启什么设置) · [手动安装](#手动安装) · [数据格式](#数据格式) · [常用命令](#常用命令) · [MIT 许可](LICENSE)

## 用一句话安装

把下面这段话发给能在 Mac 上运行终端命令的 Agent。请先把 `~/WeChatExport` 换成你的导出目录，把 `my-hub` 换成你已验证的 SSH 主机别名。如果只想保存在这台 Mac 上，把「通过 SSH 同步到 my-hub」换成「只保存在本机」。

> 请按照 https://github.com/zxlie/wechat-hub/blob/v0.1.1/AGENTS.md 安装 WeChat Hub，先检查 ~/WeChatExport 里的数据能否读取，再把所有会话最近 12 小时的消息和附件通过 SSH 同步到 my-hub，以后每 5 分钟自动更新，最后告诉我同步了多少条消息、哪些附件还没传完，不要展示聊天正文。

安装前，Agent 会先用模拟数据测试程序，再检查你指定的文件夹。如果找不到可读的消息，它会在连接服务器前停下来。**演示通过只说明程序可以运行。** 要确认持续同步生效，请在导出目录出现新消息后，核对下一轮的同步结果。

## Mac 需要开启什么设置

| 使用场景 | 需要的设置 |
| --- | --- |
| 只保存到本机 | 当前用户能读取导出目录、写入个人主目录即可。无需开启「远程登录」 |
| 从 Mac 发送到服务器 | 发送端只需能主动连接服务器。接收端要提供 SSH 服务。如果接收端也是 Mac，对应的系统设置叫「远程登录」 |
| 登录后自动同步 | 保持 macOS 用户登录。电脑睡眠时任务可能延迟，程序不会更改睡眠设置 |
| 读取加密消息 | 本版不具备这项能力。开启「远程登录」、开发者模式或防睡眠都不会让程序获得解密能力 |

本项目无需关闭系统完整性保护（SIP），也不要求开启开发者模式。请勿为了安装而降低系统安全设置。

两端都需要 Git、Python 3.9 或更高版本（含 SQLite）和足够的磁盘空间。接收端可用 macOS 或 Linux。远程安装还需要接收端能访问 GitHub，发送端能通过 SSH 免交互登录，并已核对主机指纹。建议为每个微信账号分配独立的非管理员接收账号，避免不同账号的消息混在一起。

## 手动安装

### 1. 下载并测试

```sh
git clone --depth 1 --branch v0.1.1 https://github.com/zxlie/wechat-hub.git "$HOME/.local/share/wechat-hub/v0.1.1"
cd "$HOME/.local/share/wechat-hub/v0.1.1"
python3 -B -m unittest discover
python3 -B -m wechat_hub demo
```

演示会在临时目录里生成 6 条消息和 5 个模拟附件。第二次同步时，`accepted` 和 `uploaded` 应该都为 0，表示没有重复写入。演示不检查音视频能否播放。

### 2. 检查导出目录

```sh
python3 -B -m wechat_hub preflight --source "$HOME/WeChatExport"
```

这一步只在本机抽查最多 100 条消息及其附件，不连接服务器，也不打印聊天内容。`sample_records` 是抽查条数。若为 0 或命令报错，请先核对[数据格式](#数据格式)。抽查通过并不能证明导出目录会持续更新。

### 3. 选择保存位置并启动

下面的两种方式只选一种。`init` 会立即同步一次，`--auto` 会同时开启登录后的定时任务。只同步你有权保存和传输的会话及附件。

**保存在本机**。把 `demo` 换成你要同步的会话 ID。

```sh
python3 -B -m wechat_hub init --source "$HOME/WeChatExport" --chat demo --history-hours 12 --authorized --auto
```

**保存在远程服务器**。这里的示例会同步所有会话。`pair` 会在服务器上安装接收程序、核对两端版本并创建数据库。

```sh
python3 -B -m wechat_hub pair --host my-hub
python3 -B -m wechat_hub init --source "$HOME/WeChatExport" --host my-hub --all-chats --history-hours 12 --authorized --auto
```

| 你想同步的范围 | 初始化参数 |
| --- | --- |
| 仅同步从现在开始的消息 | 省略时间参数 |
| 从安装前 12 小时开始，之后持续更新 | `--history-hours 12`，起始时间固定，不会每天向后移动 |
| 包含全部历史消息 | `--since 0` |
| 只包含指定会话 | 每个会话写一次 `--chat ID`，替换 `--all-chats` |
| 同时保存联系人名称和会话标题 | 加上 `--include-directory`，默认关闭 |
| 修改检查间隔 | `--interval 300`，单位为秒，最短 60 秒 |

## 常用命令

在安装目录中运行。发送端负责检查和推送，接收端负责保存、校验和搜索。本地模式下，两端是同一台 Mac。

| 位置 | 操作 | 命令 |
| --- | --- | --- |
| 发送端 | 查看自动任务和最近一次同步结果 | `python3 -B -m wechat_hub status` |
| 发送端 | 检查数据源和接收端连接 | `python3 -B -m wechat_hub doctor` |
| 发送端 | 立即同步一次 | `python3 -B -m wechat_hub sync` |
| 发送端 | 暂停或恢复自动同步 | `python3 -B -m wechat_hub auto disable` 或 `python3 -B -m wechat_hub auto enable` |
| 接收端 | 逐个校验附件的 SHA-256 | `python3 -B -m wechat_hub verify` |
| 接收端 | 在私密终端中搜索正文，最多显示 50 条 | `python3 -B -m wechat_hub search 关键词` |

### 如何判断是否同步完整

每轮先保存消息，再传输附件。消息已入库时，附件可能还在传输。日常同步按文件名和大小判断文件是否存在。要核对文件内容，请在接收端运行 `verify`。

| 结果 | 含义与处理 |
| --- | --- |
| `scanned = 0` | 没有符合条件的消息。检查导出目录是否更新、时间范围和会话 ID 是否正确 |
| `partial` | 有附件未传完。只要导出记录仍引用这些文件，后续任务就会重试 |
| `unavailable` | 导出记录列出了附件，但发送端找不到对应文件。没有列出的附件无法统计 |
| `missing` | 接收端缺少已知文件。确认发送端仍保留原件，再运行同步 |
| `corrupt` | 接收端文件异常。如果文件大小未变，先将异常副本移到安全位置，再重新同步 |
| `ConnectionError` | 核对 SSH 别名、主机指纹、登录权限、远端 Python 和安装目录 |
| `BlockingIOError` | 上一轮还在运行。每轮最长约一小时，5 分钟是触发间隔 |
| `FileExistsError` | 已有配置。先查看 `status`，如需恢复任务，运行 `auto enable` |

## 数据格式

以下约定供导出工具的开发者参考。微信自带的备份不能直接使用。一个导出目录只能包含下表中的一种主文件。更新时先写好新文件，再用它替换旧文件，避免读到只写了一半的数据。

| 主文件 | 格式 |
| --- | --- |
| `messages.jsonl` | UTF-8 编码，每行一条 JSON 消息 |
| `messages.sqlite3` | 明文 SQLite 快照，包含表 `messages(id, chat, time, kind, text, media)`。`media` 为 JSON 数组字符串或 NULL |
| `mirror.sqlite3` | 明文 SQLite 快照，包含视图 `v_messages(source_db, source_table, source_key, chat_id, create_time, kind, sender_id, content_text)`。没有会话 ID 的记录会被跳过 |

### JSONL 示例

```jsonl
{"id":"1","chat":"demo","time":1700000000,"kind":"text","text":"你好"}
{"id":"2","chat":"demo","time":1700000001,"kind":"image","media":["media/photo.jpg","media/thumb.jpg"]}
{"id":"3","chat":"demo","time":1700000002,"kind":"voice","media":["media/voice.silk"]}
{"id":"4","chat":"demo","time":1700000003,"kind":"video","media":["media/video.mp4"]}
{"id":"5","chat":"demo","time":1700000004,"kind":"file","media":["media/example.pdf"]}
{"id":"6","chat":"demo","time":1700000005,"kind":"emoji","media":["media/sticker.gif"]}
```

- 示例时间较早，测试时请用 `--since 0`。`time` 为 Unix 时间戳，单位是秒。
- `id`、`chat` 和 `kind` 都是非空字符串。每条消息需要稳定且全局唯一的 ID，不能以 `directory:` 开头。
- `text` 和 `media` 可以省略。附件路径相对于导出目录，必须指向 `media/` 下的普通文件。隐藏路径、符号链接、硬链接和跨目录路径均不支持。
- 程序只传输清单里列出的附件，保留文件原始内容，不做转码或语音转写。

### SQLite 和可选文件

请使用不带 WAL 文件的独立快照。使用 `mirror.sqlite3` 时，可以在同一目录放置 `media.jsonl`，用下面的格式将附件与消息关联起来。

```json
{"source_db":"db","source_table":"table","source_key":1,"media":["media/photo.jpg"]}
```

前三个字段对应 `v_messages` 中的同名字段。程序将三者转为字符串，按顺序组成紧凑的 JSON 数组作为消息 ID。

联系人和会话标题分别保存在 `contacts.jsonl` 和 `sessions.jsonl` 中。每行格式为 `{"id":"demo","text":"示例名称","time":0}`。启用后，程序只同步选定会话的这些信息，不受消息起始时间限制。

## 数据保存与卸载

配置保存在 `~/.wechat-hub/config.json`。接收端将聊天记录保存在 `~/.wechat-hub/hub/hub.sqlite3`，附件按内容摘要存入 `~/.wechat-hub/hub/blobs/`。

**接收端以明文保存数据。** 请限制账号和备份的访问权限，妥善保护磁盘。不要将真实聊天记录、密钥或附件提交到 GitHub，也不要粘贴到 Agent 对话里。

每轮都会扫描符合条件的记录，只传输有变化的内容。相同 ID 的消息会更新。删除导出目录中的消息不会删除接收端副本，旧附件也不会自动清理。

卸载前，请在原安装目录用安装时的 Python 运行 `python3 -B -m wechat_hub uninstall`。这只会移除本项目的 macOS 登录任务。本地和远程数据都会保留，确认备份后再按需清理。
