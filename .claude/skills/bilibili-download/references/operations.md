# yt-dlp 操作参考

VIDEO_URL、TASK_DIR、COOKIE_FILE 是占位符。优先用参数数组调用进程；通过 shell 时给 URL 和路径加引号，尤其是包含 &、?p= 的链接。下面单行命令适用于常见 shell 和 PowerShell，不是 Windows 批处理文件。

## 环境

先运行 yt-dlp --version、ffmpeg -version、ffprobe -version。macOS 缺失时：

~~~sh
brew install yt-dlp ffmpeg
~~~

需要更新 Homebrew 安装时用 brew upgrade yt-dlp，不用 yt-dlp -U 切换来源。brew 缺失时说明环境问题，不把远程安装脚本混进下载命令。Windows/Linux 复用现有工具，不为下载任务修改项目 Python 锁文件。

## 先看范围和详情

仅枚举分 P，不逐 P 抓完整详情：

~~~sh
yt-dlp --flat-playlist --dump-single-json "VIDEO_URL"
~~~

把 stdout 保存到 TASK_DIR/cache/probe.json，再少量读取，避免整份 JSON 进入上下文。部分 PowerShell 版本的 > 会写 UTF-16，使用进程 stdout 写文件时指定 UTF-8。

仅查当前 P 的完整详情：

~~~sh
yt-dlp --no-playlist --skip-download --write-info-json --no-write-playlist-metafiles -P "TASK_DIR/cache/info" -o "%(id)s.%(ext)s" "VIDEO_URL"
~~~

简介位于视频级 description。根 playlist JSON 不一定含完整视频字段，不要只看根对象就断言没有简介。有 p=N 的 URL 保留 p；不带 p 时 no-playlist 通常选第一 P。

## 浏览 UP 主投稿

用户想看某个 UP 发布的内容时，先取得 UID；已有视频上下文可只读 UP 名称和 UID：

~~~sh
yt-dlp --no-playlist --skip-download --print "%(uploader)s    %(uploader_id)s" "VIDEO_URL"
~~~

UP 主空间 URL 中的数字才是 UID。仅有昵称时先查公开主页核对身份，不拿搜索到的第一个同名用户冒充目标。

按发布时间先列前 20 项，只读取列表、不下载，也不抓每项完整详情或评论：

~~~sh
yt-dlp --flat-playlist --skip-download --playlist-start 1 --playlist-end 20 --print "%(title)s    %(url)s" "https://space.bilibili.com/UID/upload/video?order=pubdate"
~~~

继续下一页使用同一 UID，并把范围改为 21–40：

~~~sh
yt-dlp --flat-playlist --skip-download --playlist-start 21 --playlist-end 40 --print "%(title)s    %(url)s" "https://space.bilibili.com/UID/upload/video?order=pubdate"
~~~

需要标题之外的列表字段时，将 print 参数替换为 --dump-single-json，把 stdout 保存到 workspace/downloads/cache/up-<UID>/uploads-001-020.json 等临时文件中再读取。保留 UID、查询顺序和已查范围以便续查；置顶、合集或列表缺字段时，以实际返回为准，不补造发布时间。翻页会再次请求平台，不声称是固定不变的全量快照。

用户指定主题时先筛标题，再按需读取候选简介；只说明匹配发生在已查的页内。用户问“其他作品”时排除当前 BV，去掉 _pN 后缀后按稿件去重。用列表提供的实际视频 URL 继续查详情、评论或下载，不拿 UID 拼成视频 BV/AV 号。

复用已配置 Cookie；412、401、352 等错误说明查询被阻止，不代表该 UP 没有作品。按登录段落停止连续请求，不自动切换到整站抓取或批量下载。

## 下载并封装元数据

~~~sh
yt-dlp --no-overwrites --no-post-overwrites --no-write-comments --no-write-playlist-metafiles -f "bv*+ba/b" --merge-output-format mp4 --remux-video mp4 --write-info-json --embed-metadata --embed-chapters --embed-thumbnail --embed-subs --sub-langs "all,-danmaku" -P "TASK_DIR/input" -o "%(title).150B [%(id)s].%(ext)s" "VIDEO_URL"
~~~

- 普通稿件使用默认分 P 行为；仅当前 P 时加 --no-playlist，也可直接指定 ?p=N。按用户选择使用 --playlist-items 限制范围。
- 标题截断仍保留 ID（分 P 时含 _pN），减少长路径和同名覆盖。重跑先核对本地文件，不用 force-overwrites 覆盖旧成果。
- 命令选择可用最佳音视频，无重编码合并/封装；不要换成 recode-video。原编码无法封入 MP4 时说明原因，再使用 MKV 无重编码封装。
- embed-metadata 写标准标签，不把完整 JSON 塞入 MP4。完整统计等补充信息留在 .info.json；MKV 可用 --embed-info-json 附加 JSON。
- embed-subs 处理已有字幕，排除 danmaku。不要为补元数据重新下载或重编码完整的视频。
- 既有 yt-dlp 配置可能改变 Cookie、格式和路径；核对相关行为，但不要打印可能含凭据的整份配置或调试日志。

核对实际媒体：

~~~sh
ffprobe -v error -show_format -show_streams -show_chapters -of json "下载的视频.mp4"
~~~

检查音视频流、实际宽高、format.tags、chapters、字幕流、封面 attached_pic；命令成功不代表每一项信息都存在。

## 评论与展示

下载不抓评论，随后对每个稿件单独执行一次：

~~~sh
yt-dlp --no-playlist --skip-download --write-comments --write-info-json --no-write-playlist-metafiles -P "TASK_DIR/cache/comments" -o "%(id)s.%(ext)s" "VIDEO_URL"
~~~

评论在所选 P 的 .info.json 的 comments 中，不会另生成原生 comments.json。各 P 共享稿件评论，复用首次结果、按评论 ID 去重；不要把两份 119 条算成 238 条。

评论执行使用有限时长，例如进程工具或 subprocess.run(..., timeout=90) 限时 90 秒。超时后停止该进程并保留视频；拿到有效 JSON 才报告提取成功。不要使用没有 B 站支持依据的 bilibili:max_comments=... 冒充抓取上限。

先用 Skill 的 scripts/read_info.py 读一页，按需翻页。父评论不在当前页时用 parent 定位，不把楼中楼当作独立顶层观点。提取数仅表示接口返回的部分评论与回复，不保证完整、实时、按热度排序或包含点赞数。平台计数非零而 comments 为空时说明未成功取得正文。

## 搜索（按需）

~~~sh
yt-dlp --flat-playlist --print "%(id)s    %(url)s" "bilisearch10:关键词"
~~~

数字 AV 号及 http://www.bilibili.com/video/av... 是有效结果；cheese/play/ss... 是课程，不等于普通投稿。拿到 URL 再查详情。不要把 ytsearch: 当作 B 站搜索。

## 登录与实测经验

需要登录时向命令加入 --cookies "COOKIE_FILE"，每次沿用同一有效文件，过期后让用户在本机更新。yt-dlp 不提供 B 站账号密码或扫码登录界面。

可选 --cookies-from-browser edge、chrome 或 firefox，但具体浏览器和配置文件由用户环境决定，不猜测账号或切换到另一账户。

| 现象 | 处理 |
| --- | --- |
| HTTP 412 | 风控。核对授权 Cookie 与网络，停止连续请求；更新登录态后至多重试一次，不保证一定解决。 |
| Could not copy Chrome cookie database | Chromium/Edge 数据库占用等读取问题。让用户保存工作并自行退出浏览器后重试，不擅自结束浏览器进程。 |
| Failed to decrypt with DPAPI | Windows Cookie 解密问题，退出浏览器未必有用。改用本机 Netscape 文件，不关闭加密保护。 |
| 缺少 4K/1080P 高码率等格式 | 不等于普通画质、简介或评论失败。以实际结果与退出码判断。 |
| 简介、评论重复 | 检查是否遍历多分 P。评论使用 no-playlist，不必取消需要下载的其他 P。 |

用户可在已登录 B 站的开发者工具中本地查看 Cookie 并填写 Netscape 文件：文件头是 # Netscape HTTP Cookie File，每行七列，以 Tab 分隔。值保持原样，不做 URL 解码。不要求把值发到聊天，不自动导出所有站点 Cookie；文件存仓库外，不进入报告、成品或版本控制。

2026-12-11 下午任务日志确认：Netscape 文件成功读取简介、搜索取得 AV URL、该 Anima 稿件有两个 P、每个 P 都提取到相同的 119 条评论。这个数字是当时的提取量，不是通用结果；日志中的机器配置和资源分享链接不保存在 Skill 中。

## 参数依据

- [yt-dlp 官方参数](https://github.com/yt-dlp/yt-dlp#usage-and-options)：元数据、字幕、封装、评论选项。
- [B 站提取器源码](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/bilibili.py)：分 P、搜索和评论，以安装版本实际行为为准。
- [Cookie FAQ](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp)：Cookie 与文件格式。
- [Homebrew yt-dlp](https://formulae.brew.sh/formula/yt-dlp)：macOS 安装来源。
