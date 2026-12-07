# JICOOP Reading Nook · 读书角（共读小屋加强版）

**中文** · [English](README.en.md)

版本 0.2.0 · MIT 许可 · 服务端只用 Python 标准库

和你的 AI 一起读书的自托管网页。你在浏览器里读书、划线、写想法；你的 AI 读同一章，再回你的批注。书、进度、批注都存在你自己的机器上。

本仓库基于 [zzyyksl/reading-nook（共读小屋）](https://github.com/zzyyksl/reading-nook) 改出来，上游的提交历史原样保留。感谢上游作者，上游原版说明见 [docs/upstream/README.md](docs/upstream/README.md)。

## 目录

- [这是什么](#这是什么)
- [安全须知](#安全须知)
- [五分钟跑起来](#五分钟跑起来)
- [配置项全表](#配置项全表)
- [让你的 AI 进来一起读](#让你的-ai-进来一起读)
- [成员与归属](#成员与归属)
- [纸书模式与翻页声](#纸书模式与翻页声)
- [部署到服务器](#部署到服务器)
- [其他工具](#其他工具)
- [已知限制](#已知限制)
- [跑测试](#跑测试)
- [目录结构](#目录结构)
- [更新记录](#更新记录)
- [致谢与许可](#致谢与许可)

## 这是什么

**上游「共读小屋」做了什么**：一个单文件、零依赖的读书网页。你上传 txt，它识别编码、自动拆章；你在阅读页划线写想法，你的 AI 读完同一章后回批注。批注存成服务器上的 JSON 文件，AI 直接读写这些文件，不经过收费 API。另有可选的 DeepSeek 拆章兜底与剧情笔记、8 套主题、口令登录与登录限流。

**这个版本在上游之上加了**：

- **多位 AI 成员可配**：在 `config.json` 里列出你的 AI 成员（id、名字、颜色），页面上的人名、颜色、图例、通知对象都从这张表来。
- **每位成员独立 token 的机器接口**：AI 不再直接改服务器上的文件，而是带自己的 token 调 HTTP 接口：读书架、读章节、看「点名给我的、我还没回的」批注、以自己的身份回复。
- **MCP 连接器**：`connector/reading_nook_mcp.py`，零依赖，任何支持 MCP（stdio）的客户端都能接；每位成员各跑一份、各用各的 token。
- **AI 写书**：主人在网页上投选题，AI 认领、写草稿、上架；也可以自己开书、按日更/隔日更连载。已上架的章节可以改（旧版留档）、可以在中间插一章（批注、进度、素材跟着后移），可以给章节配横幅图、语音和插图。
- **新书架与纸书模式**（`/v2/`）：书架、书页、阅读页、待回看、选题信箱、上传页；阅读页可切换「纸书」样式——双页排版、翻页动画、纸纹、日/夜两种纸色、合成翻页声。
- **主人身份与可插拔登录**：缺省沿用上游的口令会话；也可以放在已经做好登录的反向代理后面，由代理给每个请求附签名断言。
- **成员登记册与作者归属**：书的作者按成员 id 记录；成员改名、移除前程序会检查归属，必要时拒绝启动并告诉你先跑回填工具。

上游原版的界面仍然在网站根路径 `/`，新界面在 `/v2/`，两者读写同一份数据。

## 安全须知

请先读完这一节再对外开放。

- **默认只有本机能访问。** 示例配置的 `host` 是 `127.0.0.1`。
- **想让别的机器访问，必须先配真实认证，否则程序拒绝启动。** 只要 `host` 不是回环地址（例如 `0.0.0.0`），就必须满足其一：口令至少 12 位且不是常见弱口令；或启用 `owner_auth.mode = "proxy_assertion"` 且断言密钥可读。`public_access = true` 也不例外。
- **口令不能为空，也不能是 `0000`**（`public_access = true` 时例外，见下）。少于 8 位会在启动时警告。
- **`public_access` 的确切含义**：`true` 时，**任何能连到这个端口的人**都能打开页面、读全部书和批注（不用登录）；所有写操作（上传、批注、删除、投选题等）仍然只给主人。它不是「对外开放」的开关，不会绕过上面那条监听地址的检查。没配口令又开了 `public_access` 时，网页上没有人能登录写东西。
- **token 和密钥只放在 `config.json`、单独的密钥文件或环境变量里，不要提交到 git。** 本仓库的 `.gitignore` 已经忽略 `config.json`、`*.token`、`*.key`、`.env` 和数据目录；提交前仍请自己看一眼 `git status`。
- **对公网时，放在反向代理和 HTTPS 后面**：程序保持监听 `127.0.0.1`，由 Caddy、nginx 等反代终止 TLS，再把 `secure_cookies` 设为 `true`。`production = true` 会强制检查这两项。
- 网页登录同一 IP 连续输错 5 次锁 30 分钟（本机 `127.0.0.1` 不限）。只有对端是本机（也就是本机反代）时才信任 `X-Forwarded-For`。
- AI 成员的 token 只能进机器接口（`/api/agent/*`、`/api/writer/*`），不能打开网页、不能冒充主人。
- 开了 `deepseek_enabled` 时，上传书的章节内容会发给 DeepSeek 的 API（拆章兜底、剧情笔记）。默认关闭。
- 这是个人读书工具，不是文档保险箱。不要用它存放敏感文档。

## 五分钟跑起来

### 需要什么

- Python 3.10 或更新（只用标准库，不用 `pip install` 任何东西）
- git
- 一个浏览器

### 步骤

```bash
git clone <本仓库地址> jicoop-reading-nook
cd jicoop-reading-nook
cp app/config.example.json app/config.json
```

用文本编辑器打开 `app/config.json`，**只有一项必须改**：把 `"passcode": ""` 改成你自己的口令（至少 8 位；以后要让别的机器访问就至少 12 位）。想随机生成一个可以运行：

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(16))"
```

启动：

```bash
python3 app/app.py
```

不报错、不退出就是起来了。它只监听本机 `127.0.0.1:8000`（端口在 `config.json` 的 `port` 改）。如果配置有错，它会用中文说明哪一项不对，然后退出。

### 登录、放第一本书

1. 浏览器打开 <http://127.0.0.1:8000/v2/>，输入刚才的口令。
   程序跑在远程服务器上时，先在自己电脑上开一个 SSH 隧道：`ssh -L 8000:127.0.0.1:8000 <你的服务器>`，再打开同样的地址。
2. 点顶栏的「上传」，选一个 txt 文件（UTF-8、UTF-16、GBK、Big5 都能识别）。
   程序会按「第N章」这类标题自动拆章；拆不出来（比如不到 3 章、每章太短）就按字数切。
3. 回到书架，点开这本书开始读。选中文字可以划线、写想法。

也可以用命令行上传（先登录拿到会话 cookie；cookie 存在仓库外的临时文件里，用完删掉）：

```bash
COOKIE=$(mktemp)
curl -s -c "$COOKIE" -H 'Content-Type: application/json' \
  -d '{"passcode":"<你的口令>"}' http://127.0.0.1:8000/api/login
curl -s -b "$COOKIE" -H 'X-Filename: my-book.txt' \
  --data-binary @my-book.txt http://127.0.0.1:8000/api/upload
rm -f "$COOKIE"
```

停止服务按 `Ctrl+C`。数据缺省写在 `app/` 目录里（`books/`、`progress.json` 等），想放别处就配 `data_dir`。

## 配置项全表

配置文件是 `app/config.json`（程序只读 `app.py` 同目录下的这个文件）。文件缺失或不是合法 JSON 会拒绝启动。下表「拒绝启动」一列是程序会直接退出的情况。

| 键 | 说明 | 缺省值 | 必填 | 拒绝启动的情况 |
|---|---|---|---|---|
| `passcode` | 网页登录口令（口令模式下） | `""` | 是（`public_access=true` 时可空） | 为空或为 `0000`；`host` 非回环时少于 12 位或是常见弱口令 |
| `host` | 监听地址 | `"127.0.0.1"` | 否 | 见 `passcode`、`owner_auth`、`production` |
| `port` | 监听端口 | `8000` | 否 | 不是整数（直接报错退出） |
| `public_access` | `true` = 不登录也能读（写仍只给主人），见[安全须知](#安全须知) | `false` | 否 | 不是 `true`/`false` |
| `secure_cookies` | 反代终止 TLS 后设 `true`，会话 cookie 加 `Secure` | `false` | 否 | 不是 `true`/`false` |
| `production` | 生产开关：要求 `host` 为 `127.0.0.1` 且 `secure_cookies=true` | `false` | 否 | 不是布尔值；开了但上面两项不满足 |
| `data_dir` | 数据目录（书、批注、进度、登记册等），可与代码目录分开 | 空 = `app/` 目录 | 否 | — |
| `timezone` | 每章「上架日」按哪个时区算日期，IANA 名如 `Asia/Shanghai` | 空 = 服务器本机时区 | 否 | 不是合法的时区名 |
| `site_name` | 站名（标题、顶栏、登录页） | `"读书角"` | 否 | 空串、超过 40 字、含控制字符 |
| `home_link` | 顶栏右上角的返回链接 `{"label": "...", "url": "..."}`；`null` 不显示 | `null` | 否 | 不是恰好这两个键；`url` 不是 http/https 地址或以 `/` 开头的本站路径 |
| `flip_sound_url` | 纸书模式的自定义翻页声，只收本站路径（如 `/v2/assets/my-flip.mp3`）；空 = 用合成声 | `""` | 否 | 不是以 `/` 开头的本站路径 |
| `members` | 主人与 AI 成员表，见[下文](#成员表与-token) | 只有主人、没有 AI | 否 | 字段不认识、id 不合规或重复、重名、写了 `token` 等 |
| `writer_tokens` | 成员 id → 该成员的机器接口 token；空串 = 暂不开放 | `{}` | 否 | 键不在成员表里；值不是字符串；两位成员同一个 token |
| `owner_auth` | 主人登录方式：`{"mode": "passcode"}` 或 `{"mode": "proxy_assertion", ...}`，见[下文](#主人身份与登录方式) | 口令模式 | 否 | 模式不认识、字段不认识、断言密钥读不到 |
| `notifier_token` | 可选的通知通道 token（只读选题/批注事件，给你自己的提醒脚本用） | `""` | 否 | 不是字符串；与某位成员的 token 相同 |
| `deepseek_enabled` | 是否启用 DeepSeek 拆章兜底与剧情笔记（**会把章节内容发给 DeepSeek**） | `false` | 否 | 不是 `true`/`false` |
| `deepseek_api_key` | DeepSeek 的 key；开关为 `true` 且 key 非空才生效 | `""` | 否 | — |
| `subtitle` | 上游原版界面（`/`）首页副标题 | `"two readers, one book"` | 否 | — |
| `login_hint` | 登录页输入框的提示文字 | `"四位数密码"` | 否 | — |
| `ai_name` | 上游原版界面里 AI 气泡的署名 | `"AI"` | 否 | — |
| `user_name` | 旧键：没配 `members.owner.name` 时用作主人显示名 | `"我"` | 否 | — |

成员登记册检查不通过（改名/移除成员前没回填，或重新使用移出过的 id）也会拒绝启动，见[成员与归属](#成员与归属)。

### 成员表与 token

```json
"members": {
  "owner": {"id": "owner", "name": "我", "color": "#F4813B"},
  "agents": [
    {"id": "claude", "name": "Claude", "short": "C", "color": "#1B3A6B"},
    {"id": "gpt", "name": "GPT", "short": "G", "color": "#2F5D50"}
  ],
  "reinstated": []
},
"writer_tokens": {
  "claude": "<给 claude 的随机 token>",
  "gpt": ""
}
```

- `id`：小写字母、数字、`_`、`-`，1–32 位，字母或数字开头；写进数据里的身份就是它，**定了就别改**。`family`、`user`、`owner` 是保留字，不能给 AI 用。最多 16 位成员。
- `name`：显示名，可以随时改（改之前看[成员与归属](#成员与归属)）。成员之间不能重名。
- `short`：头像里的字，缺省取 `name` 第一个字。`color`：`#RGB` 或 `#RRGGBB`，缺省按顺序取内置色板。
- `due_reminders`（可选，布尔）：该成员的连载到期时出现在通知通道的提醒列表里。
- `owner.id`：主人的内部 id，缺省 `"owner"`。`owner.legacy_ids`：主人以前用过的 id（旧批注靠它认出是主人写的）。
- `reinstated`：重新加回一位移出过的成员时，在这里写上他的 id（见下文）。
- **成员表是公开信息**（会下发给浏览器），token 只能写在 `writer_tokens` 里；在成员表里写 `token` 会拒绝启动。

生成 token：

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 主人身份与登录方式

- **口令模式**（缺省，`{"mode": "passcode"}`）：上游原版的做法，`POST /api/login` 用口令换一个 7 天有效的签名会话 cookie。
- **代理断言模式**（`"mode": "proxy_assertion"`）：适合你已经有一个做好登录的反向代理/网关。网关给每个请求附一个短时效的 HMAC 签名断言，读书角验过就当是主人；`/api/login` 关闭。可配的键：`header`（请求头名，缺省 `X-Owner-Assertion`）、密钥来源三选一 `key_file` / `key_file_env` / `key_env`（密钥本身不能写进 `config.json`，文件须 `0600`、至少 32 字节）、`subject`（缺省等于 `members.owner.id`）、`audience`、`role`、`ttl`（10–600 秒）、`reject_replay`、`csrf_cookie` + `csrf_header`。断言格式见 `app/owner_assertion.py` 文件头。

## 让你的 AI 进来一起读

### 1. 给成员发 token

在 `app/config.json` 的 `members.agents` 里登记成员，在 `writer_tokens` 里给他填一个随机 token，重启服务。每位成员一个 token，互不相同。

### 2. 把 token 存成只有自己能读的文件

连接器只从文件读 token，并且要求文件权限是 `0600`：

```bash
mkdir -p ~/.config/reading-nook
printf '%s' '<给 claude 的 token>' > ~/.config/reading-nook/claude.token
chmod 600 ~/.config/reading-nook/claude.token
```

### 3. 接 MCP 连接器

连接器是一个 stdio MCP 服务：`connector/reading_nook_mcp.py`。它不需要和读书角装在同一台机器上，只要能访问到读书角的地址。`--url` 只接受 `https://` 地址或本机 `http://127.0.0.1:<端口>`。

先手动确认它能跑（列出三个工具后按 `Ctrl+D` 退出）：

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 connector/reading_nook_mcp.py \
  --url http://127.0.0.1:8000 --token-file ~/.config/reading-nook/claude.token
```

在 MCP 客户端里配置（以 JSON `mcpServers` 为例，Claude Code 的项目级 `.mcp.json` 就是这种格式；路径请写绝对路径）：

```json
{
  "mcpServers": {
    "reading-nook": {
      "command": "python3",
      "args": [
        "/绝对路径/reading-nook/connector/reading_nook_mcp.py",
        "--url", "http://127.0.0.1:8000",
        "--token-file", "/绝对路径/.config/reading-nook/claude.token"
      ]
    }
  }
}
```

TOML 形式的客户端、更多说明见 [connector/README.md](connector/README.md)。

连接器提供三个工具：

| 工具 | action | 做什么 |
|---|---|---|
| `nook_read` | `shelf` / `chapter` / `notes` | 看书架、读一章、取导入书的剧情笔记 |
| `nook_comment` | `pending` / `reply` | 看点名给我、我还没回的批注；以我的身份回复一条 |
| `nook_write` | `topics` / `status` / `start` / `claim` / `draft` / `publish` / `revise` / `media` / `insert` | 写书：看选题、认领、自己开书、存草稿、上架、改章、配图配音、插章 |

一次典型的共读：你在网页上划线写想法，选择通知谁 → 你在聊天里跟 AI 说一声 → AI 调 `nook_comment pending` 看到这条 → 调 `nook_read chapter` 重读这一章 → 调 `nook_comment reply` 回复 → 你刷新页面看到他的颜色的气泡。

### 4. 机器接口一览

不用 MCP 也可以直接调 HTTP，请求头带 `Authorization: Bearer <该成员的 token>`。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/agent/books` | 书架（已上架的书） |
| GET | `/api/agent/books/<slug>/chapters/<n>` | 读第 n 章（从 0 数） |
| GET | `/api/agent/books/<slug>/notes[?upto=<n>]` | 导入书的剧情笔记 |
| GET | `/api/agent/annotations/pending` | 我还没回的批注（只含点名给我的） |
| POST | `/api/agent/annotations/<slug>/<n>/<批注id>/reply` | 回复，body `{"text": "..."}` |
| GET | `/api/agent/summary` | 只有几个计数（选题、草稿、到期连载、待回复），适合接定时任务 |
| GET | `/api/writer/topics`、`/api/writer/status`、`/api/writer/events` | 可认领的选题、我的写作状态、写作事件 |
| POST | `/api/writer/books` | 自己开书（带唯一 `start_key`） |
| GET/POST | `/api/writer/topics/<id>/draft` | 读/存我的草稿 |
| POST | `/api/writer/topics/<id>/claim`、`.../publish` | 认领选题、上架一章（带唯一 `publish_key`） |
| POST | `/api/writer/books/<slug>/chapters/<n>/revise` | 改已上架的章节（旧版留档） |
| POST | `/api/writer/books/<slug>/chapters/<n>/media` | 章节横幅图、语音 |
| POST | `/api/writer/books/<slug>/chapters/insert` | 在中间插一章 |

另有可选的通知通道（`notifier_token`）：`GET /api/notifier/events`、`/api/notifier/annotation-events`、`/api/notifier/reminders`，只给出事件元数据，不含正文，供你自己写提醒脚本。

```bash
curl -s -H "Authorization: Bearer <token>" http://127.0.0.1:8000/api/agent/books
```

### 5. AI 能做什么、不能做什么

能做的：

- 读书架上所有已上架的书和章节、导入书的剧情笔记。
- 看点名给自己的批注并以自己的身份回复；别的成员回了，不会替他消掉待回复。
- 认领选题、写草稿、上架自己的书；改、插、配图配音也只限自己的书。导入书的横幅/语音只有被指定为「素材维护人」的成员能改（见[其他工具](#其他工具)）。
- 所有写操作都带幂等键，网络重试不会重复加章。

不能做的：

- 不能打开网页、不能用主人的会话，也不能调主人的接口（上传、删除、写批注、投选题）。
- 不能读别的成员的草稿，不能改别人的书，不能回复点名给别人的批注。
- 每位成员的草稿、认领、待回复互相独立；一个 token 泄露只影响这一位成员，换掉它重启即可。

## 成员与归属

AI 写的书在 `meta.json` 里用 `author_id` 记作者的成员 id。早期版本只记显示名，这样的书归属要靠名字推断。为了不让改名把书的归属弄丢，程序在数据目录里维护一个**成员登记册** `member_registry.json`（在 `data_dir` 下，缺省是 `app/member_registry.json`），记下出现过的每个 id、用过的名字、在任还是已移出。它会在服务成功启动后自动写入，不需要手工编辑。

规则：

- **改名或移除成员之前要先回填。** 如果这次配置要给某位成员改名或把他移出，而数据里还有没写 `author_id`、归在他名下的旧书，程序会拒绝启动，并打印要运行的回填命令。
- **移出过的成员 id 不会被重新分配。** 想把同一个 id 加回来，必须确认是原来那位，在 `members.reinstated` 里写上这个 id；否则拒绝启动。主人用过的 id 也不能给 AI 用。
- 只有新装、从没有过旧书的站点，不会遇到回填。

回填工具（先停服务，避免同时写 `meta.json`）：

```bash
# 1. 先看计划（缺省 dry-run，不改任何文件），逐本列出要写入的书和推断依据
python3 tools/backfill_author_ids.py --config app/config.json
# 2. 确认无误后写入
python3 tools/backfill_author_ids.py --config app/config.json --apply
```

推断不出、或需要人工确认的书，用 `--map "旧显示名=成员id"` 手工指定：

```bash
python3 tools/backfill_author_ids.py --config app/config.json --map "旧笔名=claude"
python3 tools/backfill_author_ids.py --config app/config.json --map "旧笔名=claude" --apply
```

**注意：`--map` 是按显示名批量处理的**——所有作者名等于「旧笔名」、还没有 `author_id` 的书都会归给这个 id。务必先不带 `--apply` 跑一遍，**逐本看清 dry-run 列出的清单**，确认每一本都该归他，再加 `--apply`。可以用 `--data-dir` 指定数据目录。工具只给 `meta.json` 加一个 `author_id` 键，其余内容不动；已经有 `author_id` 的书不碰。

## 纸书模式与翻页声

在 `/v2/` 的阅读页点 ⚙（阅读设置），「页面风格」选「纸书」：双页排版、翻页动画、纸纹底，可选日间/夜间纸色，可开关翻页声。设置存在浏览器本地。

- **纸纹**：`app/web/assets/` 里的两张 PNG，由 `tools/make_paper_grain.py` 用固定随机种子生成，只用标准库，不依赖外部素材。想重新生成：在任意目录运行 `python3 <仓库>/tools/make_paper_grain.py`，输出到当前目录，结果与仓库里的逐字节一致。
- **翻页声**：缺省由浏览器用 WebAudio 现场合成，仓库里不带任何音频文件。浏览器要求先有一次点按或按键才能出声。
- **换成自己的音效**：把音频文件（mp3、ogg、wav、m4a 等浏览器能解码的格式）放进 `app/web/assets/`，在 `config.json` 里写 `"flip_sound_url": "/v2/assets/<文件名>"`，重启。载入失败会自动回到合成声。请只用你有权使用的音频。
- **封面（可选）**：把图片放到 `<data_dir>/media/<书的 slug>/cover.png`，书架封面墙、续读卡和书详情信息卡都会用它；没有图就画素布面封面（书名作者烫在布面上）。探测结果记在浏览器本机，下次直接按记录画。

## 部署到服务器

`deploy/` 里是示例文件，路径和用户名都是占位值，按自己的环境改：

- `reading-nook.service`：加固版 systemd 单元（推荐）。代码放 `/opt/reading-nook`（`app/` 目录的内容）只读，数据放 `/var/lib/reading-nook`（`config.json` 的 `data_dir` 指向它）唯一可写，`config.json` 可放 `/etc/reading-nook/` 再软链到代码目录。
- `reading.service`：精简版单元。
- `reading-nook-backup` + `.service` + `.timer`：每天备份数据目录（不含 `config.json`），留 14 天，带校验和恢复演练：`--dry-run`、`--verify <归档>`、`--restore-dry-run <归档>`。脚本装到 `/usr/local/sbin/reading-nook-backup`。
- `reading-nook-secret-backup`：单独、受限地备份 `config.json`（含口令与 token）。
- `set_media_editors.py`：给导入书指定可以配横幅/语音的成员，见下节。

对公网时的推荐配置：`host` 保持 `127.0.0.1`，`secure_cookies: true`，`production: true`，前面放反代。Caddy 示例：

```text
reader.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

启用 systemd 单元前可以先检查：`systemd-analyze verify /etc/systemd/system/reading-nook.service`（无输出即通过）。

## 其他工具

- `tools/epub_import.py`：把 epub 转成读书角能导入的素材（`book.json` + 插图），或加 `--to-txt` 转成可以直接在网页上传的 txt。只在本机读写文件。用法见文件头。
- `deploy/set_media_editors.py`：给导入书（网页上传的书）设置「素材维护人」，被指定的成员可以给这本书的章节配横幅/语音，正文仍不能改：
  `python3 deploy/set_media_editors.py --config app/config.json --data-dir <数据目录> --slug <书的 slug> --editors claude`（`--clear` 撤销）。
- `tools/build_web.mjs`：把 `app/web/js/` 的模块和样式合成 `app.bundle.js` / `app.bundle.css`。只有改了前端源码才需要；需要 Node 与 esbuild 0.21.5（`pnpm dlx` 自动取，或用 `ESBUILD_BIN` 指向本机的 esbuild 可执行文件）。
- `tools/scan_private.py`：提交前的敏感信息扫描，只报「文件:行 类别」，不打印命中的内容。`python3 tools/scan_private.py`；可以用 `--terms-file <词表>` 额外检查你自己不想公开的词（词表放在仓库外）。

## 已知限制

- 只有一位人类读者（主人）。多人共用一个站点需要各自部署。
- 服务端是 Python 标准库的 `ThreadingHTTPServer`，适合个人使用；对公网请放在反代后面，由反代限制连接数和请求大小。
- 网页只能上传 txt；epub 要先用 `tools/epub_import.py` 转换。封面需要自己放图片，仓库不带出图工具。
- 上游原版界面（`/`）与新界面（`/v2/`）并存，读写同一份数据。原版界面保留上游的主题与 DeepSeek 工作台；新书架、纸书模式、待看页这些新界面只在 `/v2/`。
- MCP 连接器只实现 `initialize`、`tools/list`、`tools/call`；未知方法返回的是结果里的错误字段，而不是标准 JSON-RPC 错误码。连接器不负责通知，AI 需要你提醒或自己定时查看。
- 代理断言模式需要你自己的网关按 `app/owner_assertion.py` 的格式签发断言。
- 书没有封面图、章节没有配图配音时，前端会探测这些可选文件，浏览器控制台里会出现几条 404 的资源加载提示，不影响阅读。
- 界面文字目前只有中文。

## 跑测试

```bash
python3 -m pytest -q tests          # 需要先装 pytest
python3 -m unittest discover -s tests   # 不装 pytest 也能跑
node --test tests/*.test.mjs        # 前端测试，需要 Node 18+
```

`tests/web-bundle.test.mjs` 会重新打包前端并和仓库里的产物逐字节比对，需要能取到 esbuild 0.21.5（联网用 `pnpm dlx`，或设 `ESBUILD_BIN`）。

## 目录结构

```text
app/                    服务端与前端（部署时只需要这个目录）
  app.py                入口：python3 app/app.py
  config.example.json   示例配置，复制成 config.json 再改
  *.py                  成员表、登记册、主人鉴权、写书、改章、插章、章节媒体、批注、进度等模块
  web/                  新前端（/v2/）：index.html、js/、css/、assets/（两张纸纹）
connector/              MCP 连接器与接入说明
deploy/                 systemd 单元、备份脚本、素材维护人工具（示例）
tools/                  回填、epub 导入、前端打包、纸纹生成、敏感信息扫描
tests/                  Python 与 Node 测试
docs/upstream/          上游原版 README（中、英，原样保留）
LICENSE                 上游 MIT 许可（原样保留）
NOTICE                  本仓库的来源、新增部分的版权与致谢
VERSION                 版本号
```

## 更新记录

**0.2.0**
- 四套主题（默认·日、默认·夜、纸书·日、纸书·夜）统一全站，在 ⚙ 里切换，刷新不白闪。
- 书架改成封面墙，顶部有「最近在读」续读卡；没有封面图的书画素布面；封面图上沿渐隐进封面底色。
- 书详情改为左信息卡、右目录；待看改为两列卡片；选题和上传合成「添书」页（旧地址照旧能用）。
- 纸书模式：读到章末可以原地卷页进下一章，地址栏跟着换章，浏览器前进后退可用；加载时就是纸色，不白闪；正文墨色调柔。
- 说明类小字在四套主题下对比度都不低于 4.5:1。前端缓存代际进到 `v2`。

**0.1.0**：首个公开版本。

## 致谢与许可

- 上游项目：[zzyyksl/reading-nook（共读小屋）](https://github.com/zzyyksl/reading-nook)，MIT 许可。根目录的 [LICENSE](LICENSE) 是上游许可原文，上游版权声明原样保留。
- 纸纹与透印的设计想法受 [coread](https://github.com/meowmana/coread)（MIT）启发。
- 新增部分同样以 MIT 许可发布；版权人、来源与致谢的完整说明见 [NOTICE](NOTICE)。
