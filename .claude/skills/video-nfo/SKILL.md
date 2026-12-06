---
name: video-nfo
description: >
  为本地视频生成 Kodi/Jellyfin 风格的 NFO 元数据文件。
  从视频文件和解析产物提取字段，空壳字段全部保留。
  用于给视频库补充元数据、批量生成 NFO、或在库中登记新视频时使用。
---

# 视频 NFO 生成

为视频生成同名 `.nfo` 文件（如 `仙若骂人.mp4` → `仙若骂人.nfo`），字段全部程序化提取，不写入任何工具痕迹。模板与用户视频库（movies/tvshows/tvseries）现有 NFO 的字段风格一致。

## 使用

用项目 Python 环境运行本 Skill 的脚本；需要 ffprobe 读取媒体信息。uv 项目命令前缀为 `uv run --locked python <脚本路径>`。

```sh
# 单个视频：在视频旁生成 <视频名>.nfo
uv run --locked python scripts/gen_nfo.py <视频路径>

# 批量：目录下所有视频（不递归）
uv run --locked python scripts/gen_nfo.py <目录>

# 递归批量（如整个库）
uv run --locked python scripts/gen_nfo.py <目录> --recursive
```

规则：

- **已有 `.nfo` 时跳过**，不覆盖；用户明确要求重新生成才加 `--force`。
- 每个视频一个 `.nfo`，放在视频旁；不为目录生成 `movie.nfo`（用户的库按单文件登记）。
- 逐个报告结果：生成、跳过、失败及原因。SMB 路径直接可用，UNC 形式（`//host/share`）也接受。
- 视频无法读取（损坏、SMB 不可见）时报错跳过，不生成半成品。

## 字段来源

| 字段 | 来源 |
|---|---|
| `title` / `sorttitle` | 文件名（去扩展名；sorttitle 转小写） |
| `premiered` / `year` / `dateadded` | 文件 mtime |
| `runtime` | ffprobe duration ÷ 60，向上取整，最小 1 |
| `uniqueid` / `id` | 文件 sha256 前 16 位，`type="local"` |
| `fileinfo/streamdetails` | ffprobe：视频 codec、aspect（`宽:高` 比例式）、宽高、秒数；音频 codec 与声道数 |
| `plot` / `outline` / `genre` / `studio` / `director` 等 | 空壳，留待人工或后续填充 |

空壳字段全部保留（`<xx />`），不省略——与用户库中刮削器产物风格一致。

**不写入**：任何工具名、分析目录路径、生成器版本号。`plot` 默认留空，即使解析目录里有分析正文也不自动填入——用户要求时才用 review 正文（跳过自动生成的头部表格，从正文第一个标题开始取）。

## NFO 位置与库的关系

生成的 `.nfo` 与视频同目录同名，符合 Jellyfin/Kodi 的单文件识别规则。用户的库视频本体是 `.strm`（指向 alist），`.nfo` 与 `.strm` 同名不同扩展名即可关联。

SMB 共享直接写入可能遇到目录视图不一致（Windows 网络栈缓存），批量处理 SMB 库时逐个报告成败，不要因为首个失败就中止整批。
