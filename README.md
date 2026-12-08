# Epub2Audio

**Epub2Audio（为 EPUB 制作有声书）** 是一个本地单用户工具，把无 DRM 的 EPUB 2/3
电子书转换为“每章一个 MP3”的有声书专辑。项目同时提供 Web 界面和 CLI。

当前版本已经实现从上传、分章、人工审阅、TTS 合成、音频拼装、ID3 写入到书架浏览和
浏览器播放的完整本地流程。它不是在线书城、媒体服务器或公网多租户 SaaS。

## 界面预览

### 解析与审阅

![解析与审阅界面](docs/screenshots/parse-review.png)

### 书架

![书架界面](docs/screenshots/library.png)

## 核心思路

最终有声书的结构不依赖数据库或索引文件，而是由文件系统和 MP3 标签表达：

```text
library/
  书名或清理后的图书文件夹名/
    01-第一章.mp3
    02-第二章.mp3
    ...
```

- 一本书一个独立文件夹。
- 一个章节一个 MP3。
- `TALB` 保存专辑名，也就是有声书名称。
- `TIT2` 保存章节名称。
- `TPE1` / `TPE2` 保存作者。
- `TRCK` 保存原 EPUB 章节顺序，例如 `7/24`。
- `APIC` 保存 JPEG 封面。
- `TCON` 标记为 `Audiobook`。
- `COMM` 保存字数、语言、语速、码率和来源等核验信息。

因此，只要复制图书文件夹并读取 MP3 ID3，就能在常见播放器中按专辑显示和播放；
删除转换任务也不会删除已经交付的有声书。

## 已实现能力

- 解析 EPUB 2/3 的 container、OPF、spine，以及 EPUB3 nav / EPUB2 NCX 目录。
- 按 spine 顺序提取正文，跳过非正文文档、重复文档和整篇脚注/尾注文档。
- 过滤 HTML 注释、脚注、尾注、批注、注释引用、脚本、样式、导航、页眉和页脚。
- 将表格线性化，读取 MathML 的替代文本，并将图片 `alt` 转为“插图：…”文本。
- 先为每章生成 UTF-8 TXT、章节索引和删除内容报告，再进入人工审阅。
- 在 Web 中显示章节标题、首尾预览、字数、过滤条数和已生成 MP3 信息。
- 默认全选章节，也支持只转换部分章节。
- 可在审阅阶段修改章节名称和正文；修改正文会使该章确认失效并要求重新确认。
- 可在审阅阶段或完成后修改有声书名称和作者，并同步任务、文件夹、封面和已生成 MP3。
- 使用 SHA-256 审批记录确保 TTS 只处理已确认且未变化的文本。
- 默认使用免费 `edge-tts`，默认音色 `zh-CN-YunjianNeural`（Yunjian）。
- 单次 TTS 文本硬限制为 1000 个 Unicode 字符；长章节自动分批，最终仍只生成一个章节 MP3。
- 支持 TTS 并发、超时、重试、内容寻址缓存、取消和从检查点继续。
- 使用 FFmpeg 将片段转为 PCM、拼接、响度归一化并编码为 MP3。
- 优先提取 EPUB 封面；没有可用封面时自动生成“书名 + 作者”封面。
- 封面统一输出为 400×600 纵向 JPEG，写入每个章节的 `APIC`。
- 核验 MP3 标签、封面、可解码性和“文件大小/时长是否与章节字数明显不符”。
- 提供轻量书架：扫描图书文件夹和 ID3，显示有声书、播放章节并显示播放位置。
- Web 和 CLI 均可按 `job_id` 删除任务；图书文件夹和已生成 MP3 始终保留。

## 当前边界

包含：

- Windows、macOS 或 Linux 上的本地单用户 Web 应用。
- 零构建静态前端，由 FastAPI 直接托管。
- SSE 实时进度，连接失败时前端自动退化为轮询。
- 浏览器上传 EPUB，人工审阅后生成分章 MP3。
- 书架列表、单书详情、章节播放、自动下一章和播放位置恢复。
- CLI 手工转换、分步处理、状态查询、校验、修复、缓存清理和环境诊断。

暂不包含：

- DRM 移除或受版权保护内容的传播。
- 多角色配音、背景音乐、音效和发音词典。
- M4B、M4A、MP4、流媒体或其他输出格式。
- 数据库、全文索引、跨书检索或完整媒体服务器。
- 多用户账号、权限、计费、公网部署认证和 HTTPS 终止。
- OpenAI TTS、Azure Speech 或本地 TTS 的具体适配器。
- 一键清空全部任务、Web 内删除已交付图书。
- Playwright 浏览器端到端测试和 Docker 镜像；这些属于后续演进。

当前默认的 `edge-tts` 需要联网，待朗读文本会发送给它连接的服务。应用和图书库虽然
都在本机运行，但这不等于 `edge-tts` 离线；`mock` 只用于离线流程和音频冒烟测试。

## 快速开始

要求 Python 3.11+。FFmpeg 由 `imageio-ffmpeg` 提供，不需要单独安装。

```powershell
uv venv --python 3.11
$env:UV_CACHE_DIR = (Join-Path (Get-Location) '.uv-cache')
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.\.venv\Scripts\epub2mp3.exe serve
```

浏览器打开 <http://127.0.0.1:8000>。

`serve` 会占用当前终端。需要查询或停止时，在另一个终端执行：

```powershell
.\.venv\Scripts\epub2mp3.exe serve status
.\.venv\Scripts\epub2mp3.exe serve stop
```

也可以使用已有的虚拟环境：

```powershell
.\.venv\Scripts\epub2mp3.exe serve --host 127.0.0.1 --port 8000
```

`serve` 默认只监听本机。若改为监听局域网地址，请先自行增加访问认证和 HTTPS，
不要把没有认证的本服务直接暴露到公网。

### 下载代理

如果 `edge-tts` 或依赖安装需要经过内网代理，可在当前 PowerShell 会话设置：

```powershell
$env:HTTP_PROXY = "http://127.0.0.1:7890"
$env:HTTPS_PROXY = "http://127.0.0.1:7890"
```

代理只影响当前进程环境；不需要代理时不要设置这些变量。

## Web 使用流程

### 1. 上传与解析

打开“转换”页面，拖入或选择 `.epub` 文件。服务端会：

1. 将上传文件写入 `uploads/<job-id>/source.epub`。
2. 创建任务并异步解析 EPUB。
3. 提取书名、作者、语言、章节和封面。
4. 规范化章节正文并过滤不可朗读内容。
5. 在 `.work/<job-id>/` 写入 TXT、过滤报告和审阅状态。

解析完成后，任务进入“等待审阅”。Web 页面会显示时间线、任务进度和章节列表。

### 2. 审阅与确认

审阅页支持：

- 查看章节原轨道号、标题、开头/结尾预览、字数和过滤条数。
- 查看被删除的注释和过滤原因。
- 勾选要转换的章节，默认全选，也可只选部分章节。
- 修改有声书名称和作者。
- 修改章节名称和正文。
- 查看已生成 MP3 的文件名、时长、大小、下载和试听控件。

点击 **“生成有声书”** 即表示确认当前图书信息、所选章节及其文本，不再需要额外的
“确认所选章节”按钮。服务端会为所选 TXT 计算 SHA-256 并写入 `approval.json`，
随后开始 TTS。没有选择章节时不能开始合成。

修改已确认章节的正文后，该章确认自动失效；再次点击“生成有声书”会重新确认当前文本。

### 3. 合成、拼装与校验

合成期间页面显示：

- 已选章节数、完成章节数和完成片段数。
- 已处理字符数、当前阶段和百分比。
- “取消任务”按钮。

整本书的“合成”步骤在仍处于合成状态时保持进行中；全部章节完成后才进入拼装和校验。
失败或取消后，页面提供“从检查点继续”。系统会保留已完成的章节、片段和缓存，并重新
检查未完成部分。

### 4. 交付与下载

完成后：

- 审阅页顶部信息切换为交付状态，不再显示审阅提示。
- 每章的 MP3 文件名、时长、大小、试听和下载直接显示在对应章节行中。
- 可以下载单章 MP3，也可以下载包含当前图书文件夹中全部 MP3 的 ZIP。
- 章节列表保留复选框，仅表示该章是否参与合成，不能再修改。
- 已完成任务的章节正文只能查看；有声书名称和作者仍可修改并同步到 MP3。

## 任务管理

左侧任务列表支持：

- 按书名、作者或任务 ID 搜索。
- 按全部状态、进行中、待审阅、已完成、失败/取消筛选。
- 点击任务进入详情页。
- 长书名自动换行，不再溢出列表项。

### 删除一个任务

Web 在任务详情页点击“删除任务”，确认后删除：

- `.work/<job-id>/`：转换状态、TXT、审批、分段和临时文件。
- `uploads/<job-id>/`：上传的 EPUB 副本。

不会删除：

- `library/<book-folder>/` 中的图书文件夹和 MP3。
- 已写入 MP3 的 ID3 和封面。
- 书架中的有声书条目。

运行中的任务必须先取消并等其停止，系统拒绝删除。当前没有“一键清空全部任务”的
Web 或 CLI 命令；如需清空任务列表，请逐个按 `job_id` 删除。

CLI 等价命令：

```powershell
epub2mp3 delete <job-id> --yes
```

## 书架与播放

点击顶部“书架”进入 `#/library`。书架直接扫描 `library/` 下的文件夹和 MP3 ID3：

- 文件名只用于人类浏览，章节顺序以 `TRCK` 为准。
- 标题、作者和封面来自 MP3 标签。
- 没有任何可读 MP3 的文件夹不会显示。
- 即使任务已被删除，只要图书文件夹还在，书架仍会保留这本有声书。

点击封面进入 `#/library/<book-id>`：

- 显示已交付的 MP3 章节，序号按当前音频数量显示，例如 `1/15`，而不是 EPUB 原轨道号。
- 支持单章播放，播放结束后自动进入下一章。
- “从第一章播放”在有历史进度时变为“继续播放”。
- 播放位置保存在浏览器 `localStorage`，键前缀为：

```text
epub2audio.library.progress.v1.<book-id>
```

记录包含当前文件名、播放秒数、时长和章节标题。重新打开详情页会恢复章节和时间，
但不会自动发声；整本书播放完毕后清除记录。播放进度只保存在当前浏览器，不跨设备同步。

## CLI 手册

### 常用命令

```powershell
# 检查 EPUB 和封面，不创建任务
epub2mp3 inspect .\book.epub --json

# 分步处理
epub2mp3 extract .\book.epub
epub2mp3 review <job-id>
epub2mp3 approve <job-id> --chapters 1,3-5
epub2mp3 synthesize <job-id> --provider edge --voice zh-CN-YunjianNeural --max-chars 1000

# 一步完成；不加 --yes 时会暂停并询问是否继续
epub2mp3 convert .\book.epub --chapters 1,3-5 --yes

# 离线验证完整音频流程
epub2mp3 convert .\book.epub --provider mock --yes

# 只解析和输出预估，不调用 TTS
epub2mp3 convert .\book.epub --dry-run

# Web 服务管理；serve 本身会占用当前终端
epub2mp3 serve
epub2mp3 serve status --json
epub2mp3 serve stop

# 任务查询与恢复
epub2mp3 status <job-id> --json
epub2mp3 cancel <job-id>
epub2mp3 resume <job-id>

# 专辑校验、ID3 修复、缓存和环境检查
epub2mp3 verify .\library\book-title --json
epub2mp3 repair .\library\book-title
epub2mp3 cache prune --max-size 5G
epub2mp3 doctor
```

### 主要参数

- `--config <path>`：指定 TOML 配置；未指定时读取当前目录下的 `config.toml`（如果存在）。
- `--work <path>`：覆盖任务工作目录，默认 `.work`。
- `--library <path>`：覆盖图书输出目录，默认 `library`。
- `--provider edge|mock`：选择 TTS 供应商。
- `--voice <name>`：覆盖音色。
- `--speed <number>`：覆盖语速，必须大于 0。
- `--max-chars <1..1000>`：覆盖单批 TTS 字符上限。
- `--book-folder <name>`：覆盖输出文件夹名，最终会经过安全文件名清理。
- `--chapters 1,3-5`：选择并确认指定章节。
- `--yes`：跳过 `convert` 的交互确认。
- `--dry-run`：只解析并输出章节摘要和封面信息。
- `verify --json`：输出机器可读的专辑校验报告。
- `serve status` / `serve --status`：查询 Web 服务的运行状态、PID、地址和健康检查。
- `serve stop` / `serve --stop`：停止由 CLI 启动的 Web 服务并清理状态文件。
- `serve status --json`：以 JSON 输出服务状态，便于脚本判断；服务健康时退出码为 `0`，
  未运行或健康检查失败时为 `1`。

### 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 一般处理错误 |
| `2` | 配置或参数错误 |
| `3` | EPUB 读取或解析错误 |
| `5` | TTS 合成失败 |
| `6` | 音频处理失败 |
| `7` | 专辑校验发现错误 |
| `8` | 审阅、选择或审批门禁错误 |
| `130` | 用户取消或中断 |

## 工作目录与输出目录

默认工作目录：

```text
.work/<job-id>/
  job.json                 # 书名、作者、章节、封面和来源信息
  status.json              # 当前状态、阶段、进度和错误
  selection.json           # 当前所选章节
  approval.json            # 章节文本 SHA-256 和批准时间
  cover/
    cover.jpg
    cover.json
  text/
    001-第一章.txt
    002-第二章.txt
    index.txt
  reports/
    removed-notes.txt
  chapters/
    <chapter-id>/
      segments/
        0000.mp3
        0000.done
      assembled.mp3
  temp/
  lock
  cancel.requested
```

`serve` 启动时会在 `.work/server.json` 写入 PID、监听地址和启动时间；正常退出或执行
`serve stop` 后自动删除。由外部命令直接启动的 uvicorn 服务可以被 `serve status`
查询，但 CLI 不会擅自停止它。

最终输出：

```text
library/
  book-title/
    01-第一章.mp3
    02-第二章.mp3
```

章节文件名使用原轨道号和章节标题；部分章节转换时，`TRCK` 保留原 EPUB 的章节序号，
因此允许出现 `1,3,5` 这样的轨道号空缺。书架页显示的 `1/N` 是已交付音频的播放序号，
不是 EPUB 原轨道号。

## ID3 约定

| 标签 | 内容 |
| --- | --- |
| `TALB` | 有声书名称 / 专辑名 |
| `TIT2` | 章节名称 |
| `TPE1` | 作者 |
| `TPE2` | 专辑艺术家，当前与作者相同 |
| `TRCK` | 原 EPUB 轨道号/总章节数，例如 `7/24` |
| `TCON` | `Audiobook` |
| `APIC` | JPEG 封面，front cover |
| `COMM` | `chars=...;lang=...;speed=...;bitrate_kbps=...;source=...;job=...` |

ID3 使用 ID3v2.3 和 UTF-16 写入，不依赖自定义标签。文件名只用于浏览和兼容按文件名
排序的播放器；扫描书架和计算顺序时以 `TRCK` 为准。

## 封面、音量和体积核验

封面规则：

- 优先读取 EPUB3 `cover-image`、EPUB2 `meta name="cover"`、guide 或封面 XHTML。
- 输出统一归一化为 400×600 纵向 JPEG。
- 原图等比缩放后居中放入画布，不拉伸；小图不放大。
- 默认单张封面不超过 300 KB。
- 找不到封面或封面无法解码时，本地生成“书名主标题、作者副标题”的封面。
- 每个章节 MP3 都写入同一张封面，单章复制后仍能显示专辑封面。

音频规则：

- 默认 96 kbps、44.1 kHz、单声道。
- 章节内片段按顺序拼装，片段间有短暂停顿，章节首尾有短静音。
- 优先使用 FFmpeg `loudnorm` 做响度归一化；失败时回退为普通编码。
- 输出格式只支持 MP3。

体积核验规则：

- 根据 `COMM` 中的字数、语言、语速、码率、封面大小和固定 ID3 开销估算预期大小。
- 实际文件大小或时长与预期比例明显偏离时显示警告。
- 警告不阻止完成后下载，但会出现在章节行和专辑校验结果中。
- 缺少标签、封面、轨道号、时长为零或 MP3 无法解码属于错误，不是普通警告。

## 配置

[`config.example.toml`](config.example.toml) 是完整示例。复制为项目根目录的
`config.toml` 后会被自动读取：

```powershell
Copy-Item .\config.example.toml .\config.toml
```

当前实际生效的核心配置包括：

- `[server]`：监听地址、端口、上传目录和 SSE 心跳。
- `[tts]`：供应商、音色、语言、语速、并发、字符上限、超时和重试次数。
- `[cover]`：画布宽高、JPEG 质量、大小上限和字体路径。
- `[audio]`：码率、采样率、声道、响度和片段间隔。
- `[verify]`：体积核验开关和估算参数。
- `[cache]`：TTS 缓存目录、开关和 `cache prune` 的默认大小上限。
- `[limits]`：EPUB 大小、解压总量、条目数和单章编辑字符上限。
- `[work]`、`[library]`：工作目录和图书库根目录。
- `[review].preview_chars`：审阅首尾预览截断长度。

`config.example.toml` 中仍保留 `[openai]`、`[budget]`、`[privacy]`、部分审阅开关
和音频预留项；这些不是当前已实现功能。当前 TTS 实际支持 `edge` 和 `mock`。

## 测试

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest -q
```

现有测试使用自行生成的最小 EPUB2/EPUB3 和离线 `mock` TTS，覆盖：

- EPUB 2/3 解析、nav/NCX、注释过滤和封面。
- 1000 字符限制、长句切分和 5 批次长章节。
- TXT 审批、部分章节转换、ID3/APIC 和体积告警。
- 有声书/章节改名同步、完成后只读和任务删除边界。
- FastAPI 上传、审阅、合成、书架、音频流和静态页面。

测试不访问真实 `edge-tts` 网络，也没有 Playwright 浏览器端到端测试。当前共收集
29 项测试；最近一次本机全量运行中 27 项通过、2 项 API 后台任务测试失败，任务可能
停留在 `QUEUED`。这属于仍需处理的测试稳定性问题，因此本项目不宣称“全部测试通过”。
测试失败时先检查 `.work`、`uploads` 和服务日志。

## 项目结构

```text
src/epub2mp3/
  api/          FastAPI 路由、SSE、书架接口
  ingest/       EPUB 解析、正文提取、规范化和分段
  review/       审批记录和工作 TXT 写入
  pipeline/     任务服务、TTS 调度、拼装、封面和校验
  providers/    edge-tts、mock 和供应商协议
  library/      ID3 扫描、专辑校验、修复
  work/         任务状态与文件布局
  web/          静态 SPA（HTML/CSS/JS）
  cli.py        CLI 入口
  config.py     TOML 配置
  server_control.py  Web 服务状态、PID 与停止管理
```

更详细的状态机、API 契约和设计取舍见
[项目设计文档](docs/project-design.md)。
