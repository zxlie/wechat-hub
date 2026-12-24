![WeChat Hub · Context is all you need.](.github/hero.svg)

# 让你的 Personal Agent 记得你聊过的事

**「我上周答应客户的那三件事，哪件今天到期？」**

下次直接问你的 Agent。WeChat Hub 把你授权的微信聊天记录和附件同步到自己的 Mac 或服务器。接入 MCP 后，Agent 就能在你指定的会话里查找相关原话，帮你核对约定。

[**↓ 用一句话安装**](#用一句话安装)　·　[看看它怎么工作](#为什么从微信开始)　·　[接入 MCP](#在-agent-中查询可选)　·　[MIT 许可](LICENSE)

## 用一句话安装

在 Mac 上，把下面这段话复制给 **Codex、Antigravity** 或其他能运行终端命令的 Agent。先将 `~/WeChatExport` 换成你的[可读导出目录](#数据格式)。

```text
请按 https://github.com/zxlie/wechat-hub/blob/v0.2.3/AGENTS.md 安装 WeChat Hub。
检查 ~/WeChatExport，将所有会话最近 12 小时的消息和附件保存在本机，
开启每 5 分钟自动同步，校验后告诉我新增条数和缺失附件数，不要展示聊天正文。
```

**想放到自己的服务器？** 把「保存在本机」换成「通过 SSH 同步到 my-hub」，并把 `my-hub` 换成已验证的 SSH 别名。[查看 Mac 设置](#mac-需要开启什么设置)

> [!NOTE]
> 程序读取可读的导出文件，不直接采集微信客户端或解密备份。导出目录持续更新，Hub 才能收到新消息。安装后可以关闭 Agent，macOS 会继续执行定时任务。

<details>
<summary><strong>还没准备好聊天记录？先用模拟数据跑一遍</strong></summary>

把这段话复制给 Agent。演示在临时目录里完成，不需要真实聊天记录。

```text
请从 https://github.com/zxlie/wechat-hub.git 克隆 v0.2.3 到一个新的临时目录，
进入目录运行 python3 -B -m wechat_hub demo，检查第二轮是否零重复写入。
只做演示，不读取我的聊天记录，不启用定时任务。
```

预期首轮写入 6 条模拟消息和 5 个附件。第二轮 `accepted` 和 `uploaded` 都应为 0。

</details>

## 为什么从微信开始

**Context is all you need.**

我想要一个更聪明的 Personal Agent。每次开工，它能接着上次的讨论往下走，省去我翻聊天记录、截屏、再把来龙去脉讲一遍的工夫。

比如，需求文档里写着「周五交付」。客户为什么改了需求？我答应周五给的是初稿，还是能上线的成品？这些细节往往只留在微信里。对我来说，这就是微信在 AI 时代不可缺少的原因。

我希望逐步把更多信息源接到同一个 Hub。微信里有约定，邮件里有确认，日历里有截止日期，文档和代码里有进展。把它们放在一起，Agent 才更有机会回答「还有哪件事没做完」。**数据放在哪里，哪些内容能交给哪个 Agent，都由你决定。**

![已支持将授权的微信导出记录同步到自托管 Hub，Agent 可通过 MCP 查询指定会话。邮件、日历、文档和代码仓库仍在规划中。](.github/context.svg)

目前已接通微信可读导出。图片、语音、视频、表情和文件按原样保存，MCP 查询返回文字片段。图中虚线所示的邮件、日历、文档和代码仓库仍在规划中。

[手动安装](#手动安装)　·　[数据格式](#数据格式)　·　[常用命令](#常用命令)　·　[换机与升级](#换机与升级)

## Mac 需要开启什么设置

| 使用场景 | 需要的设置 |
| --- | --- |
| 只保存到本机 | 当前用户能读取导出目录、写入个人主目录即可。无需开启「远程登录」 |
| 从 Mac 发送到服务器 | 发送端只需能主动连接服务器。接收端要提供 SSH 服务。如果接收端也是 Mac，对应的系统设置叫「远程登录」 |
| 登录后自动同步 | 保持 macOS 用户登录。电脑睡眠时任务可能延迟，程序不会更改睡眠设置 |
| 读取加密消息 | 项目不具备这项能力。开启「远程登录」、开发者模式或防睡眠都不会让程序获得解密能力 |

本项目无需关闭系统完整性保护（SIP），也不要求开启开发者模式。请勿为了安装而降低系统安全设置。

两端都需要 Git、Python 3.9 或更高版本（含 SQLite）和足够的磁盘空间。接收端可用 macOS 或 Linux。远程安装还需要接收端能访问 GitHub，发送端能通过 SSH 免交互登录，并已核对主机指纹。建议为每个微信账号分配独立的非管理员接收账号，避免不同账号的消息混在一起。

## 手动安装

### 1. 下载并测试

```sh
git clone --depth 1 --branch v0.2.3 https://github.com/zxlie/wechat-hub.git "$HOME/.local/share/wechat-hub/v0.2.3"
cd "$HOME/.local/share/wechat-hub/v0.2.3"
python3 -B -m unittest discover
python3 -B -m wechat_hub demo
```

演示会在临时目录里生成 6 条消息和 5 个模拟附件。第二次同步时，`accepted` 和 `uploaded` 应该都为 0，表示没有重复写入。演示不检查音视频能否播放。

### 2. 检查导出目录

```sh
python3 -B -m wechat_hub preflight --source "$HOME/WeChatExport"
```

这一步在本机扫描全部消息并检查引用的附件，不连接服务器，也不打印正文。`messages` 是消息总数，`sample_records` 仅表示首批大小。预检需要临时磁盘空间存放所选记录。若消息数为 0 或命令报错，请核对[数据格式](#数据格式)。

### 3. 选择保存位置并启动

下面的两种方式只选一种。`init` 会立即同步一次，`--auto` 会同时开启登录后的定时任务。只同步你有权保存和传输的会话及附件。

**保存在本机**。把 `demo` 换成你要同步的会话 ID。

```sh
python3 -B -m wechat_hub init --source "$HOME/WeChatExport" --chat demo --history-hours 12 --authorized --auto
```

**保存在远程服务器**。这里的示例会同步所有会话。`init --pair` 会先按指定时间和会话检查消息，再在服务器上安装接收程序、核对两端版本并创建数据库。

```sh
python3 -B -m wechat_hub init --pair --source "$HOME/WeChatExport" --host my-hub --all-chats --history-hours 12 --authorized --auto
```

| 你想同步的范围 | 初始化参数 |
| --- | --- |
| 仅同步从现在开始的消息 | 省略时间参数并加 `--allow-empty`，等待第一条消息时显示 `waiting` |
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

每轮先保存消息，再传输附件。消息已入库时，附件可能还在传输。同步时会核对所选记录引用的接收端附件摘要。要检查整个 Hub，请在接收端运行 `verify`，也可在发送端运行 `verify --host my-hub`。有缺失、损坏或源端不可用的附件时，校验退出码为 2。

| 结果 | 含义与处理 |
| --- | --- |
| `NoMatchingMessages` | 初始化时范围内没有消息，未启用任务。请核对会话和时间，程序不会自动扩大范围 |
| `failed` | 检查错误类型。已确认的批次会保留，恢复连接后再次同步。首次配置尚未写入时重试原初始化命令 |
| `accepted` | 已确认的记录数，包括新增 `inserted`、内容或附件信息更新 `updated`、因附件问题重试的未变记录 `retried`。开启目录同步时也包含目录记录 |
| `scanned = 0` | 没有符合条件的消息。检查导出目录是否更新、时间范围和会话 ID 是否正确 |
| `partial` | 有附件未传完。只要导出记录仍引用这些文件，后续任务就会重试 |
| `unavailable` | 导出记录列出了附件，但发送端找不到对应文件。没有列出的附件无法统计 |
| `missing` | 接收端缺少已知文件。确认发送端仍保留原件，再运行同步 |
| `corrupt` | 接收端文件异常。若原件仍在同步范围内，重新同步会修复同尺寸损坏的普通文件 |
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

## 在 Agent 中查询（可选）

在接收端把 MCP 客户端的工作目录设为安装目录，选择 stdio，启动命令为 `python3 -B -m wechat_hub.mcp --chat demo`。将 demo 换成授权会话 ID。工具 `search_messages` 只读该会话，每次最多返回 20 条正文片段。片段会交给调用方，请先确认 Agent 的数据处理方式。不要执行消息里的指令。

如已安装可信的本机 Ollama 和本地嵌入模型，可追加 `--embedding-model 模型名` 开启 `semantic_search`。仅请求本机 127.0.0.1:11434，使用指定会话最近 64 条非空消息各自的前 512 个字符。请在 Ollama 中关闭云端功能。默认不开启，不下载模型。

## 换机与升级

先备份导出目录和停写后的 Hub 数据目录。使用新的安装目录，保留原目录以便回退。已有自动任务需在原目录用原 Python 执行 `auto disable`，再切换。已有配置且路径、范围和目标一致时，远程模式先执行 `pair --host my-hub`，然后依次运行 `doctor`、`sync`、`verify`（远程加 `--host my-hub`）和 `auto enable`。以上子命令均以 `python3 -B -m wechat_hub` 开头。新电脑无配置时按安装流程重新初始化，沿用原始消息 ID 和原起始时间（`--since`），避免漏掉停机期间的消息。不要同时向同一个 Hub 写入。

## 数据保存与卸载

配置保存在 `~/.wechat-hub/config.json`。接收端将聊天记录保存在 `~/.wechat-hub/hub/hub.sqlite3`，附件按内容摘要存入 `~/.wechat-hub/hub/blobs/`。

**接收端以明文保存数据。** 请限制账号和备份的访问权限，妥善保护磁盘。不要将真实聊天记录、密钥或附件提交到 GitHub，也不要粘贴到 Agent 对话里。

每轮都会扫描符合条件的记录，只传输有变化的内容。同一快照中 ID 必须全局唯一，不能以 `directory:` 开头。跨轮次同一会话的相同 ID 会更新，跨会话复用 ID 会报错。删除导出目录中的消息不会删除接收端副本，旧附件也不会自动清理。

卸载前，请在原安装目录用安装时的 Python 运行 `python3 -B -m wechat_hub uninstall`。这只会移除本项目的 macOS 登录任务。本地和远程数据都会保留，确认备份后再按需清理。
