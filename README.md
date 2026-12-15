# videolab
个人视频实验室：汇集转录、字幕、内容理解、剪辑与生成工具，以及供 AI Agent 使用的 Skills。

## 架构分工

- **videolab（主控）**：把用户需求拆成任务，调度工具，管理工作区、缓存复用和成品交付。
- **analysis-video（AV）**：负责视频分析，包括提取已有字幕、检测画面变化、取帧、对白对齐和生成分析报告。
- **VideoCaptioner（VC）**：封装语音转录和字幕处理，负责将语音转成字幕，以及将字幕导出为 SRT、Markdown 等格式。 默认保留原语言字幕；外语视频可直接根据原文整理中文笔记和调研报告，无需逐句翻译。

详见[架构决策](docs/adr/0003-tool-responsibilities.md)。环境初始化与使用见 [AGENTS.md](AGENTS.md)。只提交项目自行维护的 Skill；AV、VC 和 OpenCLI 的官方 Skill 及其链接由环境初始化生成，不提交。

## 技术调研报告

用项目级 video-research 做快速调研、专题对比或深度验证。例如：“用现有 H3 材料比较直出、二采和超分，注明哪些已在目标硬件上验证。”专题报告默认放在课题根目录的 `research.md`，配图随 `research.images/` 保存，也可直接打开内嵌配图的 `research.html`。已有环境运行 `node scripts/link-opencli-skills.mjs` 即可刷新项目链接。

## 哔哩哔哩调研

按 [初始化说明](AGENTS.md#初始化) 配置浏览器扩展，在仓库根目录执行 `npm run setup:opencli`。OpenCLI 和两个官方使用类 Skill 仅安装到项目。只处理本地视频可跳过。

```sh
npm run -s opencli -- doctor
uv run --locked python scripts/search_bilibili.py workspace/vfx "AI 生成 Niagara 特效" "Unity AI 生成粒子特效"
```

终端每条候选显示两行：第一行是 BV 号、时长、发布日期（北京时间）、播放量、收藏量、UP 主和命中的不同关键词数，第二行是标题。简介和封面地址按需从 `candidates.json` 读取。

搜索先忽略无 BV 号的推广课程等结果，再按 `bvid` 合并，保留命中关键词、页码和排名。默认每个不同关键词为课题增加 20 条目标（可用 `--limit` 调整），例如 3 个词合计争取 60 个不同 BV，不要求各词均分。不足时轮流补页，遇空页、重复页或达到补页上限时按实际数量返回；请求失败则停止并报错。

同一课题复用 `cache/` 中的原始响应，超出目标的结果留待续查。`candidates.json` 记录实际候选数 `total` 和目标数 `goal`。新增关键词或显式追加 `--page 2` 会增加目标；重复执行同一词和页只增不减，自动补页不增加目标。`--offline` 只用缓存，`--refresh` 重查指定词和页。

搜索、UP 主投稿、简介和评论默认只读。只推荐和下载已核验的免费稿件，排除付费、会员专享、充电专属和试看内容。直接发送免费视频链接则按 [B 站项目约定](AGENTS.md#哔哩哔哩) 获取视频并查看评论。下载可能需要额外的本机媒体工具，以 OpenCLI 提示为准。

### 候选封面拼图

搜索不自动取图。需要对照封面时，第一条命令按候选顺序生成概览（每页最多 60 张，单格 384×216），第二条按指定 BV 顺序去重并生成高清拼图（每页最多 12 张，单格 768×432，细节取决于原图）。

~~~sh
uv run --locked python scripts/bilibili_covers.py workspace/vfx
uv run --locked python scripts/bilibili_covers.py workspace/vfx BV1d6Tc6JE56 BV1vvsQ6qEa5
~~~

两种模式都复用课题内的 `cache/covers/<BV号>.jpg`，仅缺失或损坏时获取封面。加 `--offline` 禁止联网，缺图时报错。拼图写入课题的 `cache/`，命令逐行输出路径。

### 按 bili-sync 默认布局下载

~~~sh
uv run --locked python scripts/download_bilibili.py BV1d6Tc6JE56
uv run --locked python scripts/download_bilibili.py BV1K1CgzvEAf --page 2 --root workspace/vfx/videos
~~~

传 BV 号或带引号的完整视频链接，短链先展开。未指定分 P 时下载该稿件全部分 P，链接里的 `p` 与 `--page` 冲突则停止。默认根目录为 `workspace/downloads/`。依赖项目 OpenCLI 的下载能力和 ffprobe，不依赖 bili-sync 服务或数据库。

- 单 P：`<标题>/<BV号>.mp4`，旁边生成同名 NFO 和 `<BV号>-poster.jpg`。
- 多 P：`<标题>/Season 1/<BV号> - S01E02.mp4`，沿用原集号并生成分集 NFO、缩略图；标题目录内生成 `tvshow.nfo` 和 `poster.jpg`。分集缩略图使用稿件封面。
- 每次先核验免费状态，逐集核对分 P。文件经 ffprobe 检查后入库，已有视频核验后复用，同名冲突或下载失败时停止。重跑可补齐缺失文件，不迁移旧下载目录。
- 标题目录的 `cache/` 保存详情和首次取得的评论列表。命令输出 JSON，包含视频路径、复用状态、时长、流类型、章节数和评论缓存路径。下载不自动分析视频。

下载脚本按 bili-sync 的 movie、tvshow、episodedetails、person 结构生成 NFO，不覆盖已有文件。UP 主资料默认写入 `<媒体根目录>/upper_face/<MID首位>/<MID>/person.nfo`，可用 `--upper-path` 指定独立根目录。稿件日期优先采用收藏时间，缺失则用发布时间；UP 主记录使用发布时间（北京时间）。OpenCLI 详情通常只有主 UP 和发布时间，缺少联合投稿、标签时不补造，也不把分区当成标签。

## 本地视频 NFO

本地视频用独立脚本生成 Kodi/Jellyfin 的同名 `.nfo`，需安装 ffprobe。元数据取自文件名、修改时间、媒体流信息和内容哈希。B 站下载仍使用专用的 bili-sync 格式，无需再运行此脚本。

~~~sh
uv run --locked python scripts/gen_nfo.py "视频.mp4"
uv run --locked python scripts/gen_nfo.py "视频目录"
uv run --locked python scripts/gen_nfo.py "视频目录" --recursive
~~~

默认只处理当前目录，跳过已有 NFO。仅在确认要覆盖时加 `--force`。

## 自动解析

默认入口自动串联预检、分离、必要的转录和一次画面对齐：

```sh
uv run --locked python scripts/analyze_video.py "视频.mp4"
```

有可用字幕时直接复用；无字幕但有音轨时，先执行 `split`，转录成功后再执行 `subtitles → frames`。转录不可用或失败就停止，不先生成无字幕报告。无音轨素材可直接分析画面；仅看画面用 `--visual-only` 明确指定。

本机已有缓存模型但项目环境缺少 faster-whisper 时，可临时附加运行依赖：

```sh
uv run --locked --with faster-whisper python scripts/analyze_video.py "视频.mp4" --offline
```

直接在视频所在目录生成 `<原名>.analysis/`（短名冲突时为 `<原名>.<扩展名>.analysis/`），包含解析记录、缓存、截图、`context.md` 和 `report.html`。新转录 `<原名>.srt` 和字幕 Markdown `<原名>.md` 与视频并列。字幕始终使用自动语言识别。`--asr auto|whisper-api|local` 可选路线，`--config` 与 `--model-dir` 沿用预检含义；`--transcript` 可直接使用已有或校正后的字幕。本地和 NAS 文件都使用视频实际路径，所在目录须可写。旧工作区不会自动迁移或删除。

运行失败后重跑会复用已完成的分离和已登记转录。输入、参数、字幕和产物未变化时，连 frames 也不重跑；校正已登记字幕后只重新对齐。源文件变化或未登记的同名输出会停止并保留旧成果。源视频不被修改，自动转录尚需通读核对。

检测参数放在 `--` 后，直接交给当前安装的 AV，例如：

```sh
uv run --locked python scripts/analyze_video.py "视频.mp4" -- --video-type screen_recording --anchor-threshold 0.05
```

标准输出为一个 JSON，包含 `frames.executions`（本次为 0 或 1）、context/report 路径及 AV 的下一步；进度写到标准错误。执行顺序见 [ADR-0002](docs/adr/0002-transcription-before-frame-alignment.md)。

## 转录预检

开始解析前运行只读检查，可一次传入多个视频：

```sh
uv run --locked python scripts/transcription_preflight.py "视频.mp4"
```

默认输出 JSON，`--format text` 输出简短说明；省略视频只检查环境。字幕按 analysis-video 的规则选择：显式 `--transcript`、文件名排序第一的外挂、可读取的内嵌文本轨。只验证能否读取，不按条数、覆盖率或语言评估质量。

预检沿用 VideoCaptioner 的配置文件与环境变量，`--config` 可指定配置。配置完整时，以默认 3 秒超时请求服务的模型列表，不上传视频或音频；模型列表可用不等于已测试转录，不支持该接口也不等于服务不能转录。`--offline` 跳过服务请求。输出不包含服务地址、密钥、响应正文或底层异常信息。

本地检查识别 Hugging Face 缓存位置及 `--model-dir` 指定的 CTranslate2 Whisper 模型目录，核对模型文件并在子进程中尝试离线 CPU 加载（限时 20 秒）。目录存在、文件完整、运行依赖齐全、模型能加载分别判断；不自动安装依赖或下载模型。若提示 `runtime_missing`，可按需用临时附加依赖复查，不改变项目依赖或锁文件：

```sh
uv run --locked --with faster-whisper python scripts/transcription_preflight.py "视频.mp4" --offline
```

结果给出复用字幕、使用 Whisper 服务、使用本地模型、准备运行环境或仅分析画面的建议。退出码 `0` 表示检查完成（不保证转录可用），`2` 表示输入或配置错误；Agent 应读取 `recommendation` 和各项 `status`。预检不修改源文件或配置，不启动转录，不生成分析目录。

验证预检程序：`uv run --locked python -m unittest discover -s tests -v`。

## 关键帧拼图

从 videolab 根目录直接运行：

~~~sh
uv run --locked analysis-video contact-sheet "视频.analysis"
uv run --locked analysis-video contact-sheet "视频.mp4" --cols 5 --cell-w 320 -o overview.jpg
~~~

无需重新解析。旧版有多个分析单元时逐个指定单元目录。默认按时间自动布局和分页，`--per-scene` 按画面分组；`--max-edge` 和 `--min-cell-w` 控制缩放后的可读性。拼图缓存位于分析目录的 `cache/sheets/`，输入或布局变化时会重建。按本次 JSON 的 `sheets` 选页，不要枚举缓存；`tokens_est` 是单独的读图估算。小字和操作参数请回看原图。

## 解析报告

analysis-video 在解析和补帧后自动生成各 run 的 `report.html`，与 `context.md`、JSON 和截图一起保存。报告支持图文时间线、选帧筛选、放大、转录搜索和明暗模式；图片内嵌，视频默认引用原文件。

只重建报告可运行 `uv run --locked analysis-video report <视频或解析目录> --run full`，加 `--embed-video` 可打包原视频。报告模板由 analysis-video 维护。

## 架构决策

影响项目范围或长期维护成本的技术决定记录在 [docs/adr/](docs/adr/README.md)。

## 参考仓库

| 仓库 | 参考内容与采用情况 |
|---|---|
| [analysis-video](https://github.com/Weydon-Ding/analysis-video) | 当前视频解析工具，提供转录、选帧、时间戳和图文索引。 |
| course2md | 已借鉴视频转图文笔记、单文件 HTML、图片内嵌和明暗模式的思路。 |
| [videoQuickNote](https://github.com/TennousuAthena/videoQuickNote) | 已借鉴可选清晰度检查和视频类型参数预设的思路；章节划分和标题生成暂未接入。 |
| [claude-real-video（CRV）](https://github.com/HUANGCHIHHUNGLeo/claude-real-video) | 已借鉴选帧报告和浏览器查看器的思路；HTML 报告与关键帧拼图由 analysis-video 提供。 |
| [Skill_Seekers](https://github.com/yusufkaraaslan/Skill_Seekers) | 已调研视频 OCR、图文对齐和知识导出，尚未接入。 |
| [VideoRAG](https://github.com/HKUDS/VideoRAG) | 已调研跨视频检索问答；可参考分段画面描述、检索后按需加密采样的思路，暂不接入其 RAG 流程。 |
