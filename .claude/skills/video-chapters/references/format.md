# 章节文件与命令

## JSON

    {
      "version": 1,
      "duration": 120.0,
      "chapters": [
        {"start": 0, "end": 42.5, "title": "问题与目标"},
        {"start": 42.5, "end": 120.0, "title": "操作演示"}
      ]
    }

时间单位为原视频起点后的秒数，最多保留毫秒精度。duration 是完整视频时长。章节从 0 开始，按顺序连续覆盖到视频结束，不允许重叠、空隙、空标题或零长度章节；无需硬凑章节数量。可额外保存 source 等来源信息。

只分析视频片段时，不把片段的局部时间轴直接写入完整视频；先完成全片章节，或另行剪出片段并转换时间轴。生成笔记时可以使用章节标题与范围作为粗目录，小标题仍按正文需要安排。

## 命令

以下路径相对本 Skill 根目录，脚本仅依赖 Python 标准库。

    python scripts/chapters.py inspect 视频.mp4
    python scripts/chapters.py validate chapters.json --video 视频.mp4
    python scripts/chapters.py export chapters.json --format markdown -o chapters.md
    python scripts/chapters.py export chapters.json --format ffmetadata -o chapters.ffmetadata
    python scripts/chapters.py embed 视频.mp4 chapters.json -o 视频.chaptered.mp4

inspect 返回视频时长、现有章节和流信息；没有章节时返回空列表。视频时长与章节文件允许最多 50 毫秒的容器舍入差异。

embed 支持 MP4、MKV 输出，复制所有可映射流，保持原有全局元数据并写入新章节；不兼容的编码会报错，不会自动转码或静默删流。已有章节需显式 --replace-chapters。导出和嵌入均默认拒绝覆盖现有目标，--force 可明确更新输出。

章节写入后逐章验证标题及时间（容许 50 毫秒的容器舍入），并检查音视频、字幕和附件的编码类型与数量。MP4 原有章节用的专用文本数据轨由新章节重建。失败时清理临时文件，保留原视频和已有输出。
