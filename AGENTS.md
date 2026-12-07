# videolab

个人视频工具与 Skills 集合。当前维护 analysis-video，其他 Skill 按需放入项目 `.claude/skills/`。

## 初始化

检查 uv 和 Git 可用，在仓库根目录执行：

```sh
uv sync --locked
uv run --locked analysis-video install-skill --dir ./.claude/skills
mkdir -p ./.claude/skills/videocaptioner
curl -fsSL https://raw.githubusercontent.com/Weydon-Ding/VideoCaptioner/master/skills/SKILL.md \
  -o ./.claude/skills/videocaptioner/SKILL.md
```

依赖由 `pyproject.toml` 和 `uv.lock` 管理，环境位于 `.venv`。analysis-video 使用项目声明的 Git 来源；项目维护的 Skill 放在 `.claude/skills/` 并纳入版本控制。analysis-video 和 videocaptioner 的 Skill 都是生成/下载的副本，不提交（见 `.gitignore`）。检查命令返回结果并读取所用的 `SKILL.md`。

## 使用

- 视频解析：使用 analysis-video Skill，在项目根目录执行 `uv run --locked analysis-video ...`。先运行 `agent-guide`、`doctor` 和 `status <视频>`，按 `next.command` 补齐产物；工具自动生成供 Agent 阅读的 `context.md`、JSON、截图和供用户浏览的 `report.html`，不以 `review` 状态为条件。交付时提供 context 和 report 链接。
- 解析报告：由 analysis-video 随解析和补帧自动刷新；单独重建用 `uv run --locked analysis-video report <视频或解析目录> --run <名称>`，打包原视频加 `--embed-video`。若当前安装版本没有 report 命令，先按维护流程更新 analysis-video。
- 字幕：支持 `.srt`、`.vtt`、`.smi`、`.ass` / `.ssa`，外挂放在视频同目录，文件名以视频名开头即可（如 `lecture.srt`、`lecture.zh.srt`、`lecture.1.ass`）。未传 `--transcript` 时取文件名排序第一的字幕，读不到再回退容器内文本轨；都没有就只分析画面。不做条数、覆盖率、语言排序等判定。
- 语音转录：先判断视频类型。直播间、口播类用本地 Whisper，转写质量明显好于免费的 `bijian`：`uv run --locked videocaptioner transcribe <视频> --asr whisper-api --language auto -o <视频>.srt`。**一律用 `--language auto`**：不传 language 参数，Whisper 按原音频语言转写。指定 `--language zh` 会让 Whisper 把英文等外语语音夹生翻译成中文（术语半中半英、句意不通）。`whisper_api` 的服务地址、密钥已在 V-C 配置中（`videocaptioner config show` 查看；fork 版已启用服务端 VAD，`vad_filter=true`），不要把内网地址写进本仓库的任何文件。`bijian` 仅中英、走 B 站云端（音频会上传），敏感素材不用它。
- 转录后必须核对：Whisper 对昵称、网络用语和语速快的脏话容易出错，转写完成后通读一遍，可疑处标出来让用户确认，不要当作事实写进报告。修正后重跑 `subtitles --force` 和 `frames` 使对白重新对齐。
- 素材类型：影视、写真、舞蹈等短镜头快速切换的素材用 `--video-type dynamic_person`。固定机位的直播、口播、长镜头**不要用**它——AdaptiveDetector 检测不到切换，会只剩 1 帧。这类素材用默认参数，必要时提高 `--anchor-threshold` 减少口型、头部微动产生的冗余帧。
- 读图顺序：先便宜后昂贵——① 读转录/对白了解内容；② 用 video-contact-sheet Skill 拼一张全片 sheet（1.5k～8k token）看画面；③ 按 sheet 定读帧策略：帧间冗余高（固定机位、静止画面）就只看 sheet 不读单帧；有真差异（转场、姿态序列）就只读重点格对应的 `frames/` 原图；格内文字不可辨（录屏、高密度文本）才回退逐帧读。不要上来就读 context.md 引用的全部图片。
- 调整检测参数：信号测量结果缓存在分析目录的 `detect_signals.npz` 和 `detect_adaptive.json`，改 `--video-type`、`--*-threshold`、`--dedup-*` 后在**原目录**重跑，只需十余秒。不要复制视频到新目录对比，那会重新解码。
- 先跑 `analyze` 不加 `--no-subtitles`：该标志会写入 `subtitles_disabled`，之后即使有字幕也不会采用，需要删掉分析目录重来。

## 私有配置

服务地址、密钥等本机信息统一放项目根目录的 `.env.local`（已忽略，不提交），字段模板见 `.env.example`。目前没有 Skill 依赖它；接入新服务时沿用同一文件，并把变量名补进 `.env.example` 的注释。不要把这些值写进 `AGENTS.md`、Skill 或其他入库文件。

## 维护

- 更新 analysis-video：`uv lock --upgrade-package analysis-video`、`uv sync --locked`，再重新生成它的 Skill。
- 更新 videocaptioner：`uv lock --upgrade-package videocaptioner`、`uv sync --locked`，再按初始化里的 `curl` 重新下载它的 Skill。
- 项目级 Skill（video-nfo、video-contact-sheet）直接维护在 `.claude/skills/` 并提交；analysis-video 和 videocaptioner 的 Skill 是副本，忽略不提交。
- 保留 `pyproject.toml`、`uv.lock`，忽略环境、analysis-video 安装副本、私有笔记和章节产物。
- 保留原视频和解析材料，如实说明验证范围。
- 不提交素材、模型、缓存或凭据；复用内容保留许可证。
- 文档直接、简洁；未经要求不提交或推送。
