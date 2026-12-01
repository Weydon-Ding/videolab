# videolab

个人视频工具与 Skills 集合。当前维护 analysis-video，其他 Skill 按需放入项目 `.claude/skills/`。

## 初始化

检查 uv 和 Git 可用，在仓库根目录执行：

```sh
uv sync --locked
uv run --locked analysis-video install-skill --dir ./.claude/skills
```

依赖由 `pyproject.toml` 和 `uv.lock` 管理，环境位于 `.venv`。analysis-video 使用项目声明的 Git 来源；项目维护的 Skill 放在 `.claude/skills/` 并纳入版本控制，analysis-video 的生成副本不提交。检查命令返回结果并读取所用的 `SKILL.md`。

## 使用

- 视频解析：使用 analysis-video Skill，在项目根目录执行 `uv run --locked analysis-video ...`。先运行 `agent-guide`、`doctor` 和 `status <视频>`，按 `next.command` 补齐产物；工具自动生成供 Agent 阅读的 `context.md`、JSON、截图和供用户浏览的 `report.html`，不以 `review` 状态为条件。交付时提供 context 和 report 链接。
- 解析报告：由 analysis-video 随解析和补帧自动刷新；单独重建用 `uv run --locked analysis-video report <视频或解析目录> --run <名称>`，打包原视频加 `--embed-video`。若当前安装版本没有 report 命令，先按维护流程更新 analysis-video。

需要语音识别时使用 `analysis-video[stt]`，保留 Git 来源；GUI 按需安装。

## 维护

- 更新 analysis-video：`uv lock --upgrade-package analysis-video`、`uv sync --locked`，再重新生成它的 Skill。
- 项目级 Skill 直接维护在 `.claude/skills/`；analysis-video Skill 由安装命令生成，不提交。
- 保留 `pyproject.toml`、`uv.lock`，忽略环境、analysis-video 安装副本、私有笔记和章节产物。
- 保留原视频和解析材料，如实说明验证范围。
- 不提交素材、模型、缓存或凭据；复用内容保留许可证。
- 文档直接、简洁；未经要求不提交或推送。
