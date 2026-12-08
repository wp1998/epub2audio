# Epub2Audio：EPUB 转分章 MP3 有声书项目设计

| 项目 | 内容 |
| --- | --- |
| 文档版本 | 1.0（实现基线） |
| 日期 | 2026-12-04 |
| 状态 | 当前代码已实现本文标注为“已实现”的能力 |
| 默认形态 | 本地单用户 Web 应用 + CLI |
| 输入 | 无 DRM 的 EPUB 2/3 |
| 输出 | 每本书一个文件夹，每章一个 MP3 |
| 数据原则 | 不使用数据库；图书文件夹和 MP3 ID3 是交付结构的唯一事实来源 |
| 技术栈 | Python 3.11+、FastAPI、静态 SPA、edge-tts、FFmpeg、mutagen、Pillow |

> 本文以当前仓库代码为实现依据，不把规划中的能力写成现状。已实现的 Web、API、CLI、
> 文件布局、ID3 标签和测试范围均可与 `src/epub2mp3/` 和 `tests/` 对照；后续能力统一
> 放在文末“当前限制与后续演进”。

## 1. 摘要

Epub2Audio 将 EPUB 电子书转换为可由普通 MP3 播放器识别的分章有声书。系统先按 EPUB
阅读顺序提取章节正文，过滤不可朗读内容并生成可审阅的 TXT；用户确认书名、作者、章节
选择和文本后，再调用 TTS 合成音频，完成章节拼装、ID3 写入和专辑校验。

交付结果不依赖数据库：

```text
library/
  书名/
    01-第一章.mp3
    02-第二章.mp3
    ...
```

- 图书名称来自 `TALB`。
- 章节名称来自 `TIT2`。
- 作者来自 `TPE1` / `TPE2`。
- 章节顺序来自 `TRCK`。
- 封面来自 `APIC`。

扫描图书文件夹并读取 ID3，即可重建有声音专辑列表和章节顺序。Web 书架只做轻量浏览和
HTML5 播放，不建立数据库、媒体索引或跨设备播放记录。

### 1.1 设计目标

1. 保证 EPUB 阅读顺序、章节边界和最终 MP3 轨道之间可追溯。
2. 在 TTS 前提供人工核查环节，避免未检查的脚注、批注或错误文本直接进入音频。
3. 用单章 MP3 降低失败范围，支持部分章节转换、断点恢复和单独下载。
4. 用文件夹和标准 ID3 表达专辑，不引入数据库迁移、索引同步和备份复杂度。
5. 默认使用免费、易接入的 `edge-tts`，同时保留可替换的供应商协议。
6. 在 Web 中完整展示上传、解析、审阅、合成、拼装、校验和交付过程。
7. 让输出目录可以被复制到手机、车载 U 盘或本地音乐库中直接按专辑播放。

### 1.2 非目标

- 不实现 DRM 移除，不提供受版权保护内容的传播能力。
- 不做多角色配音、背景音乐、音效和专业发音词典。
- 不生成 M4B、M4A、MP4 或流媒体格式，只输出 MP3。
- 不做多租户 SaaS、账号体系、计费、权限和公网认证。
- 不做完整音乐库、跨书检索、全文索引或媒体服务器。
- 不在当前版本实现 OpenAI TTS、Azure Speech 或本地 TTS 适配器。
- 不在当前版本提供 Docker 镜像、Playwright 浏览器 E2E 或一键清空全部任务。

## 2. 当前实现范围

### 2.1 已实现能力

| 领域 | 当前实现 |
| --- | --- |
| EPUB 解析 | EPUB 2/3 container、OPF、manifest、spine、EPUB3 nav、EPUB2 NCX |
| 章节提取 | 按 spine 的 linear 顺序生成章节；跳过重复、非 HTML、封面和空正文文档 |
| 正文清理 | HTML 注释、脚注、尾注、批注、注释引用、script/style/nav/header/footer 等 |
| 文本规范化 | Unicode NFKC、零宽字符、控制字符、空白和软换行处理 |
| 人工审阅 | 章节标题、首尾预览、字数、过滤条数、过滤报告、全选/部分选择 |
| 在线编辑 | 修改书名、作者、章节标题和章节正文；保存时做 SHA-256 乐观并发检查 |
| 审批门禁 | 所选章节必须有与当前 TXT 一致的审批哈希，否则拒绝 TTS |
| TTS | `edge` 和 `mock`；默认 `zh-CN-YunjianNeural`，单批不超过 1000 字符 |
| 长章节 | 按段落、句子、标点和硬边界切分；多批合成后只产出一个章节 MP3 |
| 音频处理 | PCM 中间文件、FFmpeg 拼接、响度归一化、MP3 编码 |
| ID3 | ID3v2.3，`TALB`、`TIT2`、`TPE1`、`TPE2`、`TRCK`、`TCON`、`APIC`、`COMM` |
| 封面 | EPUB 提取或本地生成；400×600 纵向 JPEG；默认不超过 300 KB |
| 校验 | 标签、封面、轨道、可解码性、部分专辑和字数/体积合理性 |
| 任务能力 | 状态文件、选择文件、审批文件、取消标记、文件锁、失败/取消后恢复 |
| 任务删除 | Web/API/CLI 按 `job_id` 删除；图书文件夹和 MP3 保留 |
| Web | 转换任务、审阅/交付合并页、SSE、轮询降级、搜索/筛选、书架、单书详情 |
| 书架 | 扫描文件夹和 ID3、封面、章节列表、单章播放、自动下一章 |
| 播放进度 | 浏览器 `localStorage` 保存最后章节和秒数，支持“继续播放” |
| CLI | `serve`、`inspect`、`extract`、`review`、`approve`、`synthesize`、`convert`、`verify`、`status`、`resume`、`cancel`、`delete`、`repair`、`cache prune`、`doctor` |

### 2.2 已明确排除

当前实现没有以下行为：

- 服务重启后自动恢复后台转换。
- 一键删除全部任务或清空 `.work`。
- 在 Web 中删除已交付图书。
- 服务端保存跨浏览器、跨设备的播放进度。
- 自动把新 EPUB 合并进已有同名专辑的完整冲突处理。
- 通过配置开启或关闭单个注释过滤规则；当前流水线使用固定提取选项。

## 3. 总体架构

### 3.1 运行结构

```mermaid
flowchart LR
  B["浏览器静态 SPA"] --> API["FastAPI /api"]
  C["CLI"] --> JS["JobService"]
  API --> JS
  JS --> UP["uploads/&lt;job&gt;/source.epub"]
  JS --> EX["ingest 解析与正文提取"]
  JS --> CV["pipeline.cover 封面处理"]
  EX --> W["工作目录 TXT / 审批 / 状态"]
  CV --> W
  W --> RV["review 审阅门禁"]
  RV --> SY["pipeline.synthesis TTS 调度"]
  SY --> PR["providers: edge / mock"]
  SY --> AU["pipeline.audio FFmpeg 拼装"]
  AU --> ID3["library.id3 写入标签"]
  ID3 --> LIB["library/&lt;book-folder&gt;/*.mp3"]
  LIB --> CAT["library.catalog 书架扫描"]
  CAT --> API
```

### 3.2 模块职责

| 模块 | 职责 |
| --- | --- |
| `api/app.py` | 创建 FastAPI 应用，挂载 API、异常处理和静态 Web |
| `api/routes.py` | 任务上传、审阅、选择、合成、取消、恢复、播放和下载接口 |
| `api/library_routes.py` | 书架列表、封面和 MP3 文件流 |
| `api/events.py` | SSE 状态流和心跳 |
| `api/schemas.py` | Pydantic 请求模型 |
| `ingest/epub.py` | container/OPF/manifest/spine/nav/NCX/封面定位和安全 ZIP 读取 |
| `ingest/extract.py` | XHTML 正文块提取、章节标题和注释过滤 |
| `ingest/normalize.py` | 段落规范化 |
| `ingest/segment.py` | TTS 批次切分 |
| `review/writer.py` | 工作 TXT、索引、过滤报告和 `job.json` |
| `review/approval.py` | 文本哈希审批、审批失效和 TTS 前门禁 |
| `pipeline/job_service.py` | 任务生命周期、编辑、改名、删除、恢复和结果聚合 |
| `pipeline/synthesis.py` | 章节切分、并发、缓存、重试、拼装、标签和状态更新 |
| `pipeline/audio.py` | FFmpeg 调用、PCM 转换、拼接和 MP3 编码 |
| `pipeline/cover.py` | EPUB 封面查找、归一化、压缩和缺省封面生成 |
| `providers/base.py` | 统一 TTS 请求、结果和 Provider 协议 |
| `providers/edge.py` | `edge-tts` 适配器 |
| `providers/mock.py` | 离线测试音频生成器 |
| `library/id3.py` | ID3 读写和 `ChapterTags` |
| `library/catalog.py` | 按文件夹和 ID3 扫描书架 |
| `library/validate.py` | 专辑、标签、封面、可解码性和体积校验 |
| `library/repair.py` | 可确定字段的 ID3 修复 |
| `work/state.py` | `JobData`、`JobChapter`、状态文件、选择和审批文件 |
| `web/` | 无构建依赖的 HTML/CSS/JavaScript 单页应用 |
| `cli.py` | CLI 子命令、参数覆盖和退出码 |
| `config.py` | TOML 配置加载与校验 |

### 3.3 关键设计决策

| 决策 | 选择 | 原因 |
| --- | --- | --- |
| 交付数据结构 | 文件夹 + MP3 ID3 | 可复制、可扫描，不需要数据库或索引 |
| 输出粒度 | 每章一个 MP3 | 单章失败可恢复，播放器定位清楚 |
| 后续处理单元 | 已确认的章节 TXT | 人工检查的内容与实际朗读内容一致 |
| 后台任务 | 工作目录 JSON + 文件标记 | 轻量、可检查、无需数据库 |
| 实时进度 | SSE，失败后退化为轮询 | 适合单向状态推送，兼容简单 |
| 音频中间格式 | PCM WAV | 规避不同 TTS 输出参数不一致 |
| 文本缓存 | 内容寻址 MP3 文件 | 相同文本和参数可复用 |
| 封面 | 每个 MP3 内嵌同一张 JPEG | 单章复制后仍能显示封面 |
| 播放器约定 | ID3v2.3 + `TALB`/`TRCK` | 常见播放器按专辑聚合和排序 |
| Web 播放 | HTML5 `audio` + HTTP Range | 不引入媒体服务器即可试听 |
| 任务删除 | 只删工作目录和上传副本 | 避免误删已交付内容 |

## 4. 端到端流程

```mermaid
sequenceDiagram
  participant U as 用户
  participant W as Web
  participant A as FastAPI
  participant J as JobService
  participant P as 解析/提取
  participant R as 审阅门禁
  participant T as TTS
  participant F as FFmpeg
  participant L as library

  U->>W: 上传 EPUB
  W->>A: POST /api/jobs
  A->>J: create_pending + start_extraction
  J->>P: 解析、过滤、分章
  P-->>J: 书名/作者/章节/封面
  J-->>W: TXT、状态和 AWAITING_REVIEW
  U->>W: 检查、编辑、勾选
  W->>A: 保存章节/选择
  U->>W: 点击“生成有声书”
  W->>A: POST /synthesize
  A->>R: 保存选择并写入审批哈希
  R->>T: 切分后的已确认文本
  T-->>F: 音频片段
  F->>L: 拼装、写 ID3、移动到章节文件
  J-->>W: SYNTHESIZING / ASSEMBLING / COMPLETED
  W-->>U: 章节试听、单章下载、专辑 ZIP、书架
```

### 4.1 上传与任务创建

1. 浏览器使用 multipart/form-data 调用 `POST /api/jobs`。
2. 服务端只接受扩展名为 `.epub` 的文件。
3. 文件内容按块写入 `uploads/<job-id>/source.epub`，避免整文件读入内存。
4. 超过 `limits.max_epub_mb`（默认 200 MB）返回 `413`。
5. 空文件或不是 ZIP/EPUB 返回 `400`。
6. 成功时创建 `QUEUED` 状态并返回 `{"job_id": "...", "status": "QUEUED"}`。
7. 解析在后台任务中执行；上传接口当前返回 HTTP `200`，不是 `202`。

### 4.2 解析与分章

解析阶段的主要步骤如下：

1. 读取 `META-INF/container.xml`，找到 OPF。
2. 读取 OPF metadata：书名、作者、语言和标识。
3. 读取 manifest、spine 和 EPUB3 nav / EPUB2 NCX 目录。
4. 只遍历 spine 中 `linear != "no"` 的 HTML 文档。
5. 跳过重复 spine 路径、非 HTML 文档、封面文档和空正文文档。
6. 清理 XHTML 不可朗读节点，提取标题、段落、引用、列表、表格、图片 alt 和公式替代文本。
7. 优先用目录标题命名章节；否则使用首个 `h1`–`h4`，再否则使用文件名。
8. 生成章节 TXT、`text/index.txt` 和 `reports/removed-notes.txt`。
9. 提取或生成封面，写入 `cover/cover.jpg` 和 `cover/cover.json`。
10. 创建默认全选的 `selection.json`，进入 `AWAITING_REVIEW`。

当前提取选项由 `JobService` 固定设置：

- `include_image_alt=True`
- `skip_footnotes=True`
- `skip_endnotes=True`
- `skip_annotations=True`
- `normalize_unicode=True`

配置文件中未实现单独的注释过滤开关。

### 4.3 人工审阅与确认

Web 审阅列表从 `GET /api/jobs/{job_id}/chapters` 获取，包含：

- `chapter_id`、原轨道 `track`、总章节 `total`。
- 当前章节标题。
- `char_count`（不计算空白字符）。
- 开头和结尾预览，默认截断 120 字符。
- `removed_notes` 数量。
- 审批状态：`unapproved`、`approved`、`changed` 或 `missing`。
- 已生成 MP3 的文件名、时长、大小和体积警告（存在时）。

点击“生成有声书”时，前端把当前选择传给：

```text
POST /api/jobs/{job_id}/synthesize
{
  "chapter_ids": ["001", "003"],
  "provider": "edge",
  "voice": "zh-CN-YunjianNeural",
  "speed": 1.0,
  "max_chars_per_segment": 1000
}
```

服务端依次执行：

1. 如请求带了 `chapter_ids`，保存当前选择。
2. 对所选章节计算 TXT 的 SHA-256 和去空白字符数。
3. 写入 `approval.json`。
4. 将状态更新为已确认/合成中。
5. 启动后台合成任务。

不存在额外的“确认所选章节”按钮或必须单独调用的审批步骤。

### 4.4 TTS、拼装与校验

合成按所选章节顺序逐章处理：

1. 读取已确认 TXT 并再次校验审批哈希。
2. 按批次上限切分文本。
3. 每章内部以有界并发合成片段。
4. 每段完成后写入片段文件和 `.done` 校验标记。
5. 所有片段完成后转换为统一 PCM，再拼装成一个 MP3。
6. 写入 ID3 和封面后，原子移动到图书文件夹。
7. 全部章节完成后扫描专辑、检查标签/封面/解码/体积。
8. 没有校验错误时标记 `COMPLETED`；有错误则任务失败。

## 5. 文件系统与数据契约

### 5.1 上传目录

```text
uploads/
  <job-id>/
    source.epub
```

上传副本只供当前任务使用。删除任务时会删除该目录，但不影响图书库。

### 5.2 工作目录

```text
.work/
  <job-id>/
    job.json
    status.json
    selection.json
    approval.json
    cover/
      cover.jpg
      cover.json
    text/
      001-章节标题.txt
      002-章节标题.txt
      index.txt
    reports/
      removed-notes.txt
    chapters/
      <chapter-id>/
        segments/
          0000.mp3
          0000.done
          ...
        assembled.mp3
        audio/
          ...
    temp/
    lock
    cancel.requested
```

#### `job.json`

保存转换任务的稳定元数据：

- `schema_version`
- `job_id`
- `created_at`
- `source_path`
- `source_sha256`
- `book.title`
- `book.author`
- `book.language`
- `book.identifier`
- `book_folder`
- `chapters[]`
- `cover.path`
- `cover.source`
- `cover.sha256`
- `warnings[]`

章节记录保存 `chapter_id`、原轨道 `track`、总章节 `total`、标题、spine 路径、
TXT 相对路径、字数和过滤条数。

#### `status.json`

保存动态任务状态：

- `job_id`
- `status`
- `phase`
- `progress`
- `message`
- `last_error`
- 章节数、选择数、完成章节数
- 片段总数、完成片段数、字符总数、已处理字符数
- 供应商、音色、语速、批次上限
- `phases_completed`
- 校验结果
- `created_at`、`updated_at`、`heartbeat_at`

#### 其他状态文件

- `selection.json`：`selected_chapter_ids` 和更新时间。
- `approval.json`：已批准章节 ID、每章文本 SHA-256、字数和批准时间。
- `lock`：同一任务的处理锁，保存 PID 和时间；超过 120 秒视为过期。
- `cancel.requested`：取消标记；合成器在片段边界检查。
- `chapters/<id>/segments/*.done`：片段文件的大小和 SHA-256 校验信息。

### 5.3 图书目录

```text
library/
  <book-folder>/
    01-第一章.mp3
    02-第二章.mp3
```

章节文件名格式：

```text
{track:02d}-{safe_filename(chapter.title)}.mp3
```

文件名只用于人类浏览和按文件名排序的播放器。书架扫描和播放器顺序以 `TRCK` 为准。
部分转换会保留原始轨道号与总章节数，例如只转换第 2 章时生成 `TRCK=2/2`，不会把
第 2 章重编号为第 1 章。

### 5.4 ID3 契约

| 标签 | 写入值 | 读取用途 |
| --- | --- | --- |
| `TALB` | 有声书名称/专辑名 | 书架标题、专辑一致性校验 |
| `TIT2` | 章节标题 | 书架章节名、重命名同步 |
| `TPE1` | 作者 | 作者显示 |
| `TPE2` | 作者 | 专辑艺术家兼容 |
| `TRCK` | `track/total` | 章节顺序和部分专辑判断 |
| `TCON` | `Audiobook` | 专辑类型标记 |
| `APIC` | JPEG，type 3（front cover） | 封面显示和一致性校验 |
| `COMM` | `chars=...;lang=...;speed=...;bitrate_kbps=...;source=...;job=...` | 字数体积核验和来源追溯 |

写入使用 `mutagen` 的 ID3v2.3、UTF-16 文本，关闭 ID3v1。`TPE1` 和 `TPE2` 当前
始终写成同一作者；作者为空时写“作者未知”。

### 5.5 书架标识与扫描

书架不使用持久化 book ID。每次扫描时：

1. 遍历 `library/` 下的直接子文件夹。
2. 只读取该文件夹顶层的 `*.mp3`；无法读取的文件跳过。
3. 按 `TRCK` 升序，再按文件名不区分大小写排序。
4. 标题取首个非空 `TALB`，作者取首个 `TPE1` 或 `TPE2`。
5. 实际音频数量取成功读取的 MP3 数；原书章节数取 `TRCK` 中最大的 total。
6. 用文件夹名的 SHA-256 前 16 位作为临时 book ID，供前端路由和封面/音频 URL 使用。

文件夹改名后 book ID 会改变，但图书内容和书架数据本身仍然存在。

## 6. 任务状态、审批、取消与恢复

### 6.1 状态机

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> PARSING
  PARSING --> AWAITING_REVIEW
  PARSING --> FAILED
  AWAITING_REVIEW --> APPROVED: 保存确认
  APPROVED --> SYNTHESIZING
  AWAITING_REVIEW --> SYNTHESIZING: 点击生成时确认
  SYNTHESIZING --> ASSEMBLING
  ASSEMBLING --> COMPLETED
  SYNTHESIZING --> FAILED
  ASSEMBLING --> FAILED
  SYNTHESIZING --> CANCELLED
  ASSEMBLING --> CANCELLED
  FAILED --> SYNTHESIZING: resume
  CANCELLED --> SYNTHESIZING: resume
```

| 状态 | 含义 |
| --- | --- |
| `QUEUED` | 任务已创建，等待后台解析 |
| `PARSING` | 正在解析 EPUB、封面和 TXT |
| `AWAITING_REVIEW` | 等待用户检查、编辑和确认 |
| `APPROVED` | 当前所选章节已全部获批，可以合成 |
| `SYNTHESIZING` | 正在调用 TTS 和拼装章节 |
| `ASSEMBLING` | 正在执行最终专辑校验 |
| `COMPLETED` | 合成和校验完成 |
| `FAILED` | 解析、TTS、音频或校验失败 |
| `CANCELLED` | 用户请求取消；已完成结果保留 |

取消接口会立即写入 `cancel.requested` 并把状态写为 `CANCELLED`。合成器在下一个可检查
边界停止，因此正在进行的单次 TTS 请求可能短暂继续。用户应等待后台任务退出后再删除任务。

### 6.2 审批门禁

审批记录以章节 TXT 内容哈希为凭据，不仅依赖“是否点过确认”这个布尔值：

- 确认时写入 `text_sha256`。
- TTS 前重新计算当前 TXT 的哈希。
- 不一致时抛出 `ApprovalRequired`，API 返回 `409`，CLI 退出码为 `8`。
- 修改章节正文会删除该章审批记录并把任务状态改回 `AWAITING_REVIEW`。
- 只修改章节标题不影响正文哈希；标题变更会同步已有 MP3 的 `TIT2` 和文件名。

这个设计避免“审阅的是旧文本，实际朗读的是新文本”的漂移。

### 6.3 恢复

恢复不是自动重启。当前实现提供：

- CLI：`epub2mp3 resume <job-id>`。
- Web：失败或取消后页面显示“从检查点继续”。
- API：`POST /api/jobs/{job_id}/resume`。

恢复时：

1. 清除取消标记。
2. 继承 `status.json` 中的供应商、音色、语速和批次上限；命令行显式参数可覆盖。
3. 已有且校验标记有效的片段直接复用。
4. 已存在且标签、作者、封面和时长符合要求的章节 MP3 可跳过。
5. 继续处理缺失章节和片段。

服务重启后，状态文件仍然存在，但后台任务不会自动恢复；需要用户再次触发 `resume`。

### 6.4 完成后的只读规则

`COMPLETED` 后：

- 章节正文和标题只能查看，不能保存。
- 章节选择不能修改。
- “全选/全不选”隐藏。
- 复选框保留，但禁用，只表示章节是否曾参与合成。
- 有声书名称和作者仍可修改，并同步文件夹、封面、所有匹配 MP3 的 `TALB`/`TPE1`/`TPE2`。

### 6.5 删除任务

删除任务删除两类数据：

1. `.work/<job-id>/`
2. `uploads/<job-id>/`

删除不会触及 `library/<book-folder>/`。因此：

- 任务列表和任务详情消失。
- 书架仍可扫描到已交付 MP3。
- 已交付 MP3 的 ID3、封面和播放能力不变。
- 运行中的 `QUEUED`、`PARSING`、`SYNTHESIZING`、`ASSEMBLING` 任务会被拒绝删除。
- 删除接口只接受 `job_id`，不提供“同时删除图书”的参数；传入 `delete_library` 也会被忽略。
- 当前没有批量删除或一键清空接口，需逐个删除。

实现还会把删除路径解析后限制在允许根目录内，并拒绝删除根目录本身。

## 7. Web 信息架构与交互

### 7.1 页面路由

| Hash 路由 | 页面 | 主要行为 |
| --- | --- | --- |
| `#/` | 转换首页 | 上传 EPUB、显示任务侧栏和转换流程 |
| `#/job/<job_id>` | 任务详情 | 解析/审阅/合成/校验/交付 |
| `#/library` | 书架 | 扫描 `library/`，展示有声书卡片 |
| `#/library/<book_id>` | 有声书详情 | 章节列表、播放器、继续播放 |

### 7.2 转换任务侧栏

- 顶栏“转换”和“书架”切换主视图。
- 侧栏显示任务数量、搜索框和状态筛选。
- 搜索匹配书名、作者、任务 ID 和状态文本。
- 状态筛选为全部、进行中、待审阅、已完成、失败/取消。
- 任务项显示书名、状态和完整 `job_id`。
- 长书名自动换行，不溢出卡片。

### 7.3 任务详情

页面由以下区域组成：

1. 图书封面、任务 ID、书名、作者、章节数、已选数、语言和音色。
2. “编辑名称与作者”和“删除任务”操作。
3. 时间线：上传、解析、审阅、合成、拼装、校验、交付。
4. 合成中的进度和统计：已选章节、完成章节、完成片段、已处理字符。
5. 审阅和交付合并区。

时间线规则：

- `phases_completed` 表示已经完成的阶段。
- 合成状态下，“合成”步骤保持 active，即使此前已经写入阶段完成标记。
- 完成后的“审阅与选择”提示标题隐藏，不再显示“检查将要朗读的文本”。

### 7.4 审阅/交付合并页

未完成时：

- 显示“检查将要朗读的文本”提示。
- 默认全选；可全选、全不选或逐章勾选。
- 可展开章节编辑章节名称和正文。
- 显示“生成有声书”及供应商、音色、语速、单批上限。
- 点击生成即确认当前选择。

完成时：

- 隐藏审阅提示和合成设置卡。
- 显示交付摘要：专辑名、作者、转换章节数、总时长、总大小和警告。
- 不重复显示封面，因为任务头部已有封面。
- 章节行显示 MP3 文件名、时长、大小、体积状态、播放器和单章下载。
- 顶部提供整张专辑 ZIP 下载和刷新校验。

### 7.5 编辑书名和作者

解析完成后即可打开书名/作者编辑器。保存时：

- 更新 `job.json` 和任务列表名称。
- 如新名称冲突，文件夹名使用来源哈希或递增后缀，不覆盖已有异名专辑。
- 重新从源 EPUB 选择封面；源文件不存在时按新名称和作者生成封面。
- 更新任务封面文件和 `cover.json`。
- 遍历当前任务图书文件夹中的 MP3，更新 `TALB`、`TPE1`、`TPE2` 和 `APIC`。
- 如任务已完成，重新生成校验结果。

### 7.6 实时状态

- 任务开始后前端连接 `GET /api/jobs/{job_id}/events`。
- 服务端以 SSE `event: status` 推送状态；心跳使用注释帧 `: ping`。
- 状态没有变化时不会重复发送完整状态。
- 前端连接失败或服务端终止流后，关闭 EventSource 并以约 2.5 秒间隔轮询任务状态。
- 完成或失败后停止轮询。

## 8. 书架与浏览器播放

### 8.1 书架列表

`GET /api/library` 每次实时扫描图书库，不缓存到数据库。卡片显示：

- 封面。
- 书名和作者。
- 实际 MP3 数与原书章节数的关系。
- 总时长和总大小。
- 文件夹名。

没有可读 MP3 的文件夹不会出现在书架上。

### 8.2 单书详情

点击封面进入 `#/library/<book_id>`。详情页：

- 读取 `/api/library` 并找到对应 book。
- 按 `TRCK` 排序章节。
- 显示当前已交付音频的播放序号 `1/N`，而不是 EPUB 原轨道号。
- 显示标题、时长、大小和播放按钮。
- 支持单章播放和播放结束自动进入下一章。
- 有历史进度时，主按钮显示“继续播放”；否则显示“从第一章播放”。

### 8.3 音频传输

书架音频接口：

```text
GET /api/library/{book_id}/tracks/{filename}
```

- 只接受 `library/<book-folder>/` 下的直接 `.mp3` 文件。
- 拒绝带目录的 `filename`，防止路径穿越。
- 返回 `audio/mpeg` 和 `Accept-Ranges: bytes`。
- FastAPI `FileResponse` 支持浏览器 Range 请求，可拖动进度条。

任务详情中的章节试听则通过章节 ID 查找轨道号对应的 MP3：

```text
GET /api/jobs/{job_id}/chapters/{chapter_id}/audio
```

### 8.4 播放位置

播放位置保存在浏览器本地：

```text
localStorage["epub2audio.library.progress.v1.<book-id>"]
```

记录字段：

- 文件名。
- 播放秒数。
- 音频时长。
- 章节标题。
- 更新时间和轨道索引。

保存时机包括播放暂停、进度更新节流、页面隐藏、页面卸载和拖动进度后。重新打开详情页时：

1. 根据文件名定位章节。
2. 加载音频元数据后恢复到保存的秒数。
3. 主按钮变为“继续播放”。
4. 不自动播放，避免浏览器自动播放策略阻止或产生意外声音。

整本书播放结束后清除记录。若 MP3 文件被替换、文件夹改名或浏览器存储被清理，旧进度
无法恢复，这是设计上的可接受降级。

## 9. HTTP API

### 9.1 任务 API

| 方法 | 路径 | 作用 | 主要响应 |
| --- | --- | --- | --- |
| `POST` | `/api/jobs` | 上传 EPUB 并创建任务 | `200`，`job_id`、`QUEUED` |
| `GET` | `/api/jobs` | 任务列表，按更新时间倒序 | `jobs[]` |
| `GET` | `/api/jobs/{job_id}` | 任务状态、图书摘要和当前选择 | 状态对象 |
| `PUT` | `/api/jobs/{job_id}/book` | 修改书名/作者并同步已生成 MP3 | 更新数量和任务 |
| `DELETE` | `/api/jobs/{job_id}` | 删除任务数据和上传副本 | 删除路径，`library_preserved=true` |
| `GET` | `/api/jobs/{job_id}/events` | SSE 状态流 | `text/event-stream` |
| `GET` | `/api/jobs/{job_id}/chapters` | 章节列表和当前选择 | `chapters[]`、`selection[]` |
| `GET` | `/api/jobs/{job_id}/chapters/{chapter_id}` | 章节正文、哈希、预览和过滤报告 | 章节详情 |
| `PUT` | `/api/jobs/{job_id}/chapters/{chapter_id}` | 保存正文/标题 | 更新后的章节详情 |
| `PUT` | `/api/jobs/{job_id}/selection` | 保存章节选择 | 选择 ID 列表 |
| `POST` | `/api/jobs/{job_id}/chapters/{chapter_id}/approve` | 确认单章 | 审批结果 |
| `POST` | `/api/jobs/{job_id}/approve` | 确认当前或指定选择 | 审批结果 |
| `POST` | `/api/jobs/{job_id}/synthesize` | 保存选择、确认并启动合成 | `200`，`SYNTHESIZING` |
| `POST` | `/api/jobs/{job_id}/cancel` | 写入取消请求 | 状态对象 |
| `POST` | `/api/jobs/{job_id}/resume` | 从检查点继续 | `200`，`QUEUED` |
| `GET` | `/api/jobs/{job_id}/result` | 返回专辑校验结果 | 校验报告 |
| `GET` | `/api/jobs/{job_id}/chapters/{chapter_id}/audio` | 章节试听 | `audio/mpeg` |
| `GET` | `/api/jobs/{job_id}/chapters/{chapter_id}/download` | 单章下载 | `audio/mpeg` + 文件名 |
| `GET` | `/api/jobs/{job_id}/cover` | 任务封面 | `image/jpeg` |
| `GET` | `/api/jobs/{job_id}/download` | 当前图书文件夹 ZIP | `application/zip` |

### 9.2 书架与健康检查

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| `GET` | `/api/library` | 扫描并返回全部有声书及章节 |
| `GET` | `/api/library/{book_id}/cover` | 从首个有封面的 MP3 返回封面 |
| `GET` | `/api/library/{book_id}/tracks/{filename}` | 流式返回 MP3，支持 Range |
| `GET` | `/api/health` | 返回 `{"ok": true, "service": "epub2mp3"}` |
| `GET` | `/api/docs` | FastAPI OpenAPI 文档 |

### 9.3 错误约定

- EPUB 解析错误：HTTP `400`。
- 任务不存在：HTTP `404`。
- 审阅、选择、审批或运行状态冲突：HTTP `409`。
- 章节选择请求格式/章节 ID 无效：HTTP `400`。
- 上传过大：HTTP `413`。

API 是本地单用户接口，默认没有身份认证和 CSRF 防护。不要直接暴露到不可信网络。

## 10. TTS、分段和音频拼装

### 10.1 Provider

当前只注册两个 Provider：

| 名称 | 说明 | 网络 |
| --- | --- | --- |
| `edge` | `edge-tts.Communicate(text, voice, rate=...)` | 需要网络 |
| `mock` | 用 FFmpeg 生成固定音调的离线测试音频 | 不需要网络 |

`TTSProvider` 协议包含：

- `name`
- `max_chars`
- `supports_ssml`
- `supports_speed`
- `async synthesize(request)`

新增供应商需要实现协议并在 `providers/registry.py` 注册。当前代码没有 OpenAI 或本地
TTS 实现，`config.example.toml` 中的 `[openai]` 只是预留配置。

### 10.2 默认参数

| 参数 | 默认值 |
| --- | --- |
| 供应商 | `edge` |
| 音色 | `zh-CN-YunjianNeural` |
| 语言（ID3） | `zh-CN` |
| 语速 | `1.0` |
| 并发 | `3` |
| 单批上限 | `1000` Unicode 字符 |
| 超时 | `60` 秒 |
| 重试次数 | `4` |
| 缓存 | `.cache/tts`，默认启用 |
| 输出码率 | `96 kbps` |
| 采样率 | `44100 Hz` |
| 声道 | 单声道 |

配置和 API 请求中的批次上限都会被限制在 `1..1000`，不能静默截断或超过。

### 10.3 分段策略

`ingest/segment.py` 的处理顺序：

1. 规范化换行并去除整体空白。
2. 按空行分出段落。
3. 按中文句号、问号、感叹号、分号、省略号和英文句界拆句。
4. 超长句优先按逗号、顿号、冒号等软边界切分。
5. 仍超长时按空白和单词边界切分。
6. 最后才按固定字符数硬切。
7. 把相邻句子装箱到不超过 `max_chars`。

批次之间保留段落分隔或空格。单章可以产生多个片段，但最终只生成一个章节 MP3。

### 10.4 合成和缓存

缓存键由以下内容组成：

```text
provider + voice + model + speed + text
```

缓存文件为 `.cache/tts/<sha256>.mp3`。每个片段还有 `.done` 文件记录大小和 SHA-256；
标记与音频不一致时重新生成。`cache prune` 只清理缓存目录下的 MP3，按最久未使用时间
删除，直到低于 `--max-size` 或 `[cache].max_size_gb`。当前实现不会在每次转换后自动
按高水位清理缓存。

### 10.5 章节拼装

`pipeline/audio.py` 的步骤：

1. 生成 250 ms 章节开头静音。
2. 每段转换为 44.1 kHz、单声道 PCM WAV。
3. 片段间加入默认 450 ms 静音。
4. 追加 600 ms 章节结尾静音。
5. 使用 FFmpeg concat 编码为 MP3。
6. 优先应用 `loudnorm=I=-19:TP=-3:LRA=11`。
7. 响度滤镜失败时回退为普通 MP3 编码，仍保留标签和文件有效性校验。

`chapter_gap_ms` 在当前音频实现中未使用；章节之间没有额外的跨章节拼装，因为每章是
独立 MP3。

## 11. 封面、ID3 与校验

### 11.1 封面选择

封面候选顺序：

1. EPUB3 manifest 中 `properties="cover-image"` 的图片。
2. EPUB2 metadata 中 `name="cover"` 指向的 manifest 项。
3. guide 中 `type="cover"` 指向的图片或 XHTML。
4. 文件名包含 `cover` 的图片。
5. 封面 XHTML 中的第一张可用图片。

封面文件只从 EPUB 本地读取，不访问远程 URL。没有候选或图片解码失败时，生成缺省封面
并记录警告。

### 11.2 封面归一化

- 画布固定为配置的宽高，默认 400×600，纵向。
- 原图等比缩放后居中放入画布。
- 不拉伸、不放大，小图保留原始像素并放入深色画布。
- 统一转为 JPEG，默认质量 88。
- 压缩后仍超过默认 300 KB 时降低质量或继续缩小。
- 配置校验限制宽 `1..400`、高 `1..600`，且高必须大于宽。

### 11.3 写入和同步

- 合成章节时，从 `cover/cover.jpg` 读取同一个封面写入每个 MP3 的 `APIC`。
- 修改书名/作者时重新提取或生成封面，并同步当前图书文件夹内的 MP3。
- 修改章节标题时，若已有对应 MP3，重命名文件并更新 `TIT2`。
- 已完成任务不允许修改章节正文，但允许改书名/作者。

### 11.4 专辑校验

`library/validate.py` 的 `verify_album` 是可独立运行的文件级校验器，不依赖工作目录：

- 扫描顶层 `*.mp3`。
- 读取 ID3 和音频时长。
- 可选调用 FFmpeg 解码检查。
- 检查封面能否解码、是否为 JPEG、尺寸是否超限。
- 检查专辑、作者、类型、封面和轨道是否一致。
- 检查轨道重复和不连续。
- 检查文件名排序是否与 `TRCK` 顺序一致。
- 根据字数、语言、语速、码率、封面和 ID3 开销估算大小/时长。

会导致错误的典型情况：

- 没有 MP3 文件。
- 无法读取 MP3/ID3。
- 缺少 `TALB`、`TIT2`、作者或 `TRCK`。
- 时长为零或文件为空。
- 缺少 APIC、封面不是 JPEG、封面尺寸超限。
- FFmpeg 无法解码。
- 专辑名不一致、封面哈希不一致、轨道号重复。

只会产生警告的典型情况：

- `TPE1` 与 `TPE2` 作者不同。
- 内容类型不一致。
- 部分转换导致轨道号不连续。
- 文件名排序与 `TRCK` 不一致。
- 字数与文件大小或音频时长明显偏离预期。

体积估算会读取 `COMM` 中的 `chars`、`lang`、`speed` 和 `bitrate_kbps`，并计入封面
字节和固定 ID3 开销。缺少 `chars` 时只提示“无法执行字数体积核验”，不伪造估算结果。

### 11.5 修复

`epub2mp3 repair <album-folder>` 只做保守修复：

- 用出现次数最多的现有 `TALB` 作为专辑名，否则使用文件夹名。
- 用出现次数最多的作者作为作者；无法确定时拒绝猜测。
- 用现有轨道号或文件名前缀补 `TRCK`。
- 为空 `TCON` 写入 `Audiobook`。
- 为缺少封面的文件复制同一专辑中最常见的封面。

它不会重建音频、修改正文、修复损坏 MP3 或删除文件。无法确定的字段会保留或报错。

## 12. 安全、隐私与配置

### 12.1 EPUB 输入防护

- 要求 `.epub` 扩展名、非空文件和有效 ZIP。
- 上传默认最大 200 MB。
- 解压后总量默认最大 1 GB，条目数默认最大 5000。
- 对大于 64 MB 且压缩比异常高的包拒绝为疑似压缩炸弹。
- 拒绝 `..`、绝对路径、反斜杠路径、符号链接和加密条目。
- 使用 `defusedxml` 解析 XML，避免外部实体和网络实体解析。
- 通过受控 ZIP 读取，不把 EPUB 解压到工作区外的任意位置。
- 不加载 EPUB 中的远程图片、字体或样式资源。

### 12.2 本地应用边界

- 默认监听 `127.0.0.1:8000`。
- 没有账号、权限、CORS 白名单和 CSRF 防护。
- 单次构建默认使用一个 Uvicorn worker；同一任务用文件锁阻止重复处理。
- 不应直接暴露到公网或不可信局域网。
- 需要局域网访问时，应在前面增加反向代理、认证和 HTTPS。

### 12.3 隐私

- 图书、工作状态、缓存和封面都保存在本机目录。
- 不使用数据库，不建立外部内容索引。
- `edge` 供应商需要网络，待朗读文本会发送给 `edge-tts` 所连接的服务。
- 需要完全离线处理时应使用 `mock` 做流程测试，或后续实现本地 TTS Provider。
- 工作目录会保留 TXT 和审批记录；删除任务可清理这些副本，图书文件夹仍会保留。
- 网页顶部的“本地处理”描述的是应用和图书库的本地形态，不代表 `edge-tts` 不需要网络。

### 12.4 配置读取

默认配置搜索顺序：

1. 显式 `--config <path>` 指定的文件。
2. 当前工作目录下的 `config.toml`（存在时）。
3. 没有配置文件时使用代码默认值，配置根目录为当前工作目录。

配置根目录决定相对路径 `uploads`、`.work`、`library` 和 `.cache` 的基准。命令行
`--work`、`--library` 会覆盖对应路径。

当前实际读取的配置组：

- `[server]`
- `[tts]`
- `[cover]`
- `[audio]`
- `[verify]`
- `[cache]`
- `[limits]`
- `[work]`
- `[library]`
- `[review].preview_chars`

`config.example.toml` 中的 `[openai]`、`[budget]`、`[privacy]`、`server.workers`、
`tts.fallback_provider`、`audio.chapter_gap_ms`、部分 `[review]` 和 `[text]` 项是
预留或尚未接入的配置键，不应被理解为当前已生效功能。

## 13. CLI 设计

### 13.1 命令

| 命令 | 作用 |
| --- | --- |
| `serve` | 启动 Uvicorn Web 服务 |
| `inspect <epub>` | 只解析，输出书名、作者、章节、字符和封面摘要 |
| `extract <epub>` | 解析并生成工作 TXT，不进入 TTS |
| `review <job-id>` | 输出章节列表、首尾预览、字数、过滤条数 |
| `approve <job-id>` | 确认当前选择或 `--chapters` / `--all` |
| `synthesize <job-id>` | 合成已确认的章节 |
| `convert <epub>` | 串联解析、审阅提示、确认和合成 |
| `verify <book-folder>` | 只读校验专辑文件夹和 ID3 |
| `status <job-id>` | 查看任务状态，支持 `--json` |
| `resume <job-id>` | 从工作目录检查点继续 |
| `cancel <job-id>` | 写入取消请求 |
| `delete <job-id>` | 删除任务数据和上传副本，保留图书 |
| `repair <book-folder>` | 保守修复确定性 ID3 字段 |
| `cache prune` | 按大小清理 TTS 缓存 |
| `doctor` | 检查 FFmpeg、依赖和目录可写性 |

### 13.2 参数行为

- `--config`、`--work`、`--library` 是大多数命令的公共参数。
- `--provider`、`--voice`、`--speed`、`--max-chars` 可覆盖默认 TTS 参数。
- `convert` 没有 `--yes` 时会显示章节摘要并询问是否继续。
- `convert --chapters 1,3-5` 会先设置并确认所选章节。
- `convert --dry-run` 只调用 inspect，不创建任务、不调用 TTS。
- `--book-folder` 会经过安全文件名清理，并可能提示清理后的名称。
- `--max-chars` 不在 `1..1000` 时，CLI 返回配置/参数错误。
- `verify` 发现错误时返回退出码 `7`；只有警告时返回 `0`。

### 13.3 退出码

| 退出码 | 原因 |
| --- | --- |
| `0` | 成功 |
| `1` | 一般处理失败 |
| `2` | 配置或参数错误 |
| `3` | EPUB 错误 |
| `5` | TTS 错误 |
| `6` | 音频错误 |
| `7` | 专辑校验发现错误 |
| `8` | 审批/选择门禁错误 |
| `130` | 用户中断或任务取消 |

CLI 与 Web 共用 `JobService`、审批文件、合成器、音频处理和校验代码，不维护两套业务
逻辑。Web 只增加 HTTP/SSE 和静态界面。

## 14. 测试与验证

### 14.1 测试类型

当前测试位于 `tests/`，使用临时目录、自行生成的最小 EPUB2/EPUB3 和离线 `mock`
TTS：

| 文件 | 覆盖 |
| --- | --- |
| `test_ingest.py` | EPUB3 nav、EPUB2 NCX、注释过滤、封面、预览和字数 |
| `test_segment.py` | 1000 字符上限、5000 字符 5 批、长句硬切 |
| `test_pipeline.py` | 部分选择、ID3/APIC、长章节、审批变更、改书名/章节名、删除边界 |
| `test_api.py` | 上传、审阅、合成、书架、音频流、编辑、结果、删除和静态页面 |
| `test_cli.py` | 命令注册、max-chars 错误、mock 转换、inspect、删除保留图书 |

运行方式：

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest -q
```

### 14.2 当前验证状态

截至本文更新时，测试集合共 29 项。最近一次全量运行结果为 27 项通过、2 项失败：

- `test_api_partial_review_and_synthesis`
- `test_api_delete_job_returns_404_and_rejects_running_job`

两项都涉及 FastAPI `TestClient` 下上传后的后台任务，日志显示任务可能停留在
`QUEUED`，导致章节列表或状态断言失败。该现象已在 Windows 测试环境中观察到，和
书架、ID3、CLI、真实 Web 任务主流程无关，但仍应作为后续测试稳定性问题处理。因此本文
不声称“全部测试通过”。

现有测试没有覆盖：

- 浏览器端 Playwright E2E。
- 真实 `edge-tts` 网络调用和代理设置。
- 进程级重启后的手动恢复。
- 大批量书库扫描性能。
- 真实 MP3/ID3 播放器的完整兼容性矩阵。

### 14.3 手工验收重点

1. 上传 EPUB 后能看到任务从解析进入等待审阅。
2. 章节列表显示书名、作者、标题、首尾预览和字数。
3. 修改书名/作者后，任务列表、文件夹、封面和已生成 MP3 标签同步。
4. 修改章节标题后，TXT 清单、MP3 文件名和 `TIT2` 同步。
5. 未选择章节时不能开始合成；选择部分章节只生成对应 MP3。
6. 长章节超过 1000 字符时仍只生成一个章节 MP3。
7. 完成后章节正文只读，审阅提示和合成卡隐藏，章节行显示 MP3 信息和下载控件。
8. 书架可打开、封面正常，播放序号为当前已交付音频的 `1/N`。
9. 刷新或重新进入单书详情时显示“继续播放”，不自动播放。
10. 删除任务后书架仍有图书和 MP3，任务列表不再显示该任务。

## 15. 当前限制与后续演进

### 15.1 已知限制

- `edge-tts` 是网络服务，不是离线 TTS。
- 服务重启后不会自动恢复后台任务，需要手动 `resume`。
- 未提供一键清空全部任务；只能逐个删除 `job_id`。
- 未提供 Web 内删除图书；删除已交付内容需要在文件系统中手动管理。
- 书架每次请求都全量扫描，大量书籍时可能变慢；这是不使用数据库的权衡。
- 播放进度只存在当前浏览器，不跨设备同步。
- 播放器兼容性只按标准 MP3/ID3v2.3 设计，尚未形成 VLC、手机、车载等实机矩阵。
- 文本提取对复杂版式、漫画、图表和数学公式只做降级处理。
- 单 worker 的单机运行模型不适合公网多租户。

### 15.2 后续可演进

1. 增加 OpenAI TTS 或本地 TTS Provider，并实现供应商回退和密钥管理。
2. 增加 Docker/Compose 和反向代理示例，同时明确认证边界。
3. 增加 Playwright E2E、真实网络 Provider 合同测试和恢复故障注入。
4. 优化大批量书架扫描，例如增量目录缓存，但最终结构仍以文件夹和 ID3 为准。
5. 提供受控的“批量清理任务”和“删除指定图书”功能，并保持与任务删除分离。
6. 增加跨设备播放进度同步时，应明确其可选服务端存储与隐私影响。
7. 增加更完整的播放器兼容性和车载/移动设备实机验收记录。

## 16. 结论

当前实现采用“文件系统 + ID3”的轻量交付模型，将人工审阅、审批哈希、TTS 分段缓存、
章节级音频输出、专辑校验和 Web 可视化串成一条可恢复的本地流水线。核心数据路径没有
数据库依赖，任务工作目录可以删除，最终图书文件夹仍能被书架和普通播放器直接识别。

后续工作应优先修复后台任务测试稳定性，并在不破坏 ID3 交付契约的前提下扩展 TTS
供应商、部署方式和播放器兼容性验证。
