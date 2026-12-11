# videolab
个人视频实验室：汇集转录、字幕、内容理解、剪辑与生成工具，以及供 AI Agent 使用的 Skills。

视频解析使用 analysis-video，输出转录、图片、时间戳和 HTML 报告。环境初始化与使用见 [AGENTS.md](AGENTS.md)。项目维护的 Skill 放在 `.claude/skills/` 并纳入版本控制；analysis-video 的生成副本不提交。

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
