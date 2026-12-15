# videolab
个人视频实验室：汇集转录、字幕、内容理解、剪辑与生成工具，以及供 AI Agent 使用的 Skills。

## 架构分工

- **videolab（主控）**：把用户需求拆成任务，调度工具，管理工作区、缓存复用和成品交付。
- **analysis-video（AV）**：负责视频分析，包括提取已有字幕、检测画面变化、取帧、对白对齐和生成分析报告。
- **VideoCaptioner（VC）**：封装语音转录和字幕处理，负责将语音转成字幕，以及将字幕导出为 SRT、Markdown 等格式。 默认保留原语言字幕；外语视频可直接根据原文整理中文笔记和调研报告，无需逐句翻译。

详见[架构决策](docs/adr/0003-tool-responsibilities.md)。环境初始化与使用见 [AGENTS.md](AGENTS.md)。只提交项目自行维护的 Skill；AV、VC 和 OpenCLI 的官方 Skill 及其链接由环境初始化生成，不提交。

## 哔哩哔哩调研

按 [初始化说明](AGENTS.md#初始化) 配置浏览器扩展，在仓库根目录执行 `npm run setup:opencli`。OpenCLI 和两个官方使用类 Skill 仅安装到项目。只处理本地视频可跳过。

```sh
npm run -s opencli -- doctor
npm run -s opencli -- bilibili search "AI 游戏特效" --limit 5
```

搜索、UP 主投稿、简介和评论默认只读。直接发送视频链接则按 [B 站项目约定](AGENTS.md#哔哩哔哩) 获取视频并查看评论。下载可能需要额外的本机媒体工具，以 OpenCLI 提示为准。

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

任务默认位于 `workspace/<视频名>_<源路径短哈希>/`，也可指定 `--workspace` 或 `--task-dir`。新转录保存到 `output/<原名>.srt`，字幕始终使用自动语言识别。`--asr auto|whisper-api|local` 可选路线，`--config` 与 `--model-dir` 沿用预检含义；`--transcript` 可直接使用已有或校正后的字幕。网络视频先按 AGENTS.md 缓存，传本地实际输入并用 `--source` 指定真实源视频。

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
| [claude-real-video（CRV）](https://github.com/HUANGCHIHHUNGLeo/claude-real-video) | 已借鉴选帧报告和浏览器查看器的思路，在 analysis-video 中实现 HTML 解析报告；连续帧拼图待评估。 |
| [Skill_Seekers](https://github.com/yusufkaraaslan/Skill_Seekers) | 已调研视频 OCR、图文对齐和知识导出，尚未接入。 |
| [VideoRAG](https://github.com/HKUDS/VideoRAG) | 已调研跨视频检索问答；可参考分段画面描述、检索后按需加密采样的思路，暂不接入其 RAG 流程。 |
