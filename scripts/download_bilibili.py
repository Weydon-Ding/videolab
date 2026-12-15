"""按 bili-sync 默认目录规则下载一个免费 B 站稿件。"""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urlsplit

import httpx

if __package__:
    from . import bilibili_nfo
    from .bilibili_covers import load_cover
    from .check_free_video import check_video
    from .search_bilibili import read, save
else:
    import bilibili_nfo
    from bilibili_covers import load_cover
    from check_free_video import check_video
    from search_bilibili import read, save


PROJECT = Path(__file__).resolve().parents[1]
CLI = PROJECT / "node_modules/@jackwener/opencli/dist/src/main.js"
BV = r"BV[0-9A-Za-z]{10}"


def parse_source(source, page):
    if re.fullmatch(BV, source):
        bvid = source
    else:
        url = urlsplit(source)
        match = re.fullmatch(fr"/video/({BV})/?", url.path)
        if url.scheme not in ("https", "http") or url.hostname not in (
            "www.bilibili.com", "bilibili.com", "m.bilibili.com"
        ) or not match:
            raise ValueError("请传入 BV 号或已展开的 B 站视频链接")
        bvid = match[1]
        pages = parse_qs(url.query, keep_blank_values=True).get("p", [])
        if pages:
            if len(pages) != 1 or not pages[0].isdecimal() or page not in (None, int(pages[0])):
                raise ValueError("链接中的分 P 参数无效或与 --page 冲突")
            page = int(pages[0])
    if page is not None and page < 1:
        raise ValueError("分 P 序号必须大于 0")
    return bvid, page


def folder_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]+', '_', title.strip())
    name = re.sub(r'^\.+|\.+$', '_', name)
    if not name:
        raise ValueError("视频标题为空")
    if re.match(r'^(con|prn|aux|nul|com\d|lpt\d)(\.|$)', name, re.I):
        name = name.replace('.', '_.', 1) if '.' in name else name + '_'
    return name


class OpenCLI:
    def __init__(self):
        self.last = None

    def __call__(self, command, bvid, *options):
        if self.last is not None:
            time.sleep(max(0, 5 - (time.monotonic() - self.last)))
        result = subprocess.run(
            ["node", str(CLI), "bilibili", command, bvid, *options, "--window", "background"],
            cwd=PROJECT, stdout=subprocess.PIPE, timeout=3600 if command == "download" else 90,
        )
        self.last = time.monotonic()
        response = json.loads(result.stdout)
        if result.returncode or response.get("ok") is not True or not isinstance(response.get("data"), list):
            code = response.get("error", {}).get("code", result.returncode)
            raise ValueError(f"OpenCLI {command} 请求失败：{code}")
        return response


def details(response, bvid, page=None):
    status = check_video(response)
    if status:
        raise ValueError("付费、会员、充电或试看稿件，已跳过" if status == 1 else "无法确认免费状态")
    fields = {row["field"]: row.get("value") for row in response["data"]}
    if fields.get("bvid") != bvid or not fields.get("title") or not str(fields.get("parts")).isdecimal():
        raise ValueError("详情与稿件不符或缺少分 P 清单")
    if page is not None and (str(fields.get("page")) != str(page) or not fields.get("cid")):
        raise ValueError(f"无法核对 P{page} 的序号和 CID")
    return fields


def probe(path, metadata):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-show_format",
         "-of", "json", str(path)], capture_output=True, timeout=90,
    )
    if result.returncode or result.stderr:
        raise ValueError(f"ffprobe 检查失败，未覆盖文件：{path}")
    data = json.loads(result.stdout)
    streams = [stream["codec_type"] for stream in data["streams"]
               if not stream.get("disposition", {}).get("attached_pic")]
    duration = float(data["format"].get("duration", 0))
    expected = int(metadata.get("duration_sec") or 0)
    if ("video" not in streams or not math.isfinite(duration) or duration <= 0
            or expected and abs(duration - expected) > max(3, expected * 0.01)):
        raise ValueError(f"缺少视频流或时长不符，请核对：{path}")
    return dict(duration=duration, streams=streams, chapters=len(data.get("chapters", [])))


def publish(source, target):
    if os.name == "nt":
        source.rename(target)
    else:
        os.link(source, target)


def media(cli, bvid, page, target, metadata, temp):
    if target.exists():
        return dict(path=str(target), reused=True, **probe(target, metadata))
    rows = cli("download", bvid, "--page", str(page), "--output", str(temp))["data"]
    if len(rows) != 1 or rows[0].get("bvid") != bvid or rows[0].get("status") != "success":
        raise ValueError(f"OpenCLI 下载 {bvid} P{page} 失败")
    files = list(temp.glob("*.mp4"))
    if len(files) != 1 or not files[0].name.startswith(f"{bvid}_p{page}_") or files[0].is_symlink():
        raise ValueError(f"下载结果无法唯一匹配 {bvid} P{page}")
    info = probe(files[0], metadata)
    publish(files[0], target)
    return dict(path=str(target), reused=False, **info)


def write_nfo(target, kind, fields, temp, episode=None):
    if target.exists():
        return
    path = temp / target.name
    path.write_bytes(bilibili_nfo.render(kind, fields, episode).encode("utf-8"))
    publish(path, target)
    path.unlink(missing_ok=True)


def write_people(directory, video):
    directory = directory.resolve()
    for mid, _, _ in bilibili_nfo.uppers(video):
        folder = directory / mid[0] / mid
        if folder.resolve() != folder:
            raise ValueError("UP 主目录不可重定向")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "person.nfo"
        if not target.exists():
            with TemporaryDirectory(dir=folder) as staging:
                write_nfo(target, "person", dict(video, mid=mid), Path(staging))


def download(root, source, page=None, cli=None, upper_path=None):
    bvid, selected = parse_source(source, page)
    cli = cli or OpenCLI()
    response = cli("video", bvid)
    video = details(response, bvid)
    count = int(video["parts"])
    if count < 1 or selected and selected > count:
        raise ValueError(f"分 P 超出范围，共 {count} 集")
    folder = root.resolve() / folder_name(video["title"])
    season = folder / "Season 1" if count > 1 else folder
    cache = folder / "cache"
    for directory in (folder, season, cache):
        if directory.resolve() != directory:
            raise ValueError(f"目标目录不可重定向：{directory}")
    record = cache / "video.json"
    if record.exists():
        old = details(read(record), bvid)
        if (int(old["parts"]) == 1) != (count == 1):
            raise ValueError("稿件的单 P/多 P 结构已变化，请先检查旧目录")
    elif folder.exists() and any(folder.iterdir()):
        existing = list(season.glob("*.mp4"))
        pattern = re.escape(bvid) + (r" - S01E[0-9]{2,}" if count > 1 else "")
        if not existing or not all(re.fullmatch(pattern, path.stem) for path in existing):
            raise ValueError("同名目录已有其他内容，未覆盖；请换用其他根目录")
    cache.mkdir(parents=True, exist_ok=True)
    season.mkdir(exist_ok=True)
    save(record, response)
    files = []
    for number in ([selected] if selected else range(1, count + 1)):
        fields = video
        stem = bvid
        if count > 1:
            part = cli("video", bvid, "--page", str(number))
            fields = details(part, bvid, number)
            if fields.get("series_title") != video["title"] or int(fields["parts"]) != count:
                raise ValueError("分 P 清单发生变化，已停止")
            part_record = cache / f"p{number}.json"
            if part_record.exists() and details(read(part_record), bvid, number)["cid"] != fields["cid"]:
                raise ValueError(f"P{number} 的 CID 已变化，未覆盖旧文件")
            save(part_record, part)
            stem += f" - S01E{number:02}"
        with TemporaryDirectory(dir=root, prefix=".bili-") as staging:
            temp = Path(staging).resolve()
            target = season / f"{stem}.mp4"
            files.append(media(cli, bvid, number, target, fields, temp))
            if len(files) == 1:
                write_people(upper_path or root / "upper_face", video)
            if count > 1:
                write_nfo(folder / "tvshow.nfo", "tvshow", video, temp)
                write_nfo(target.with_suffix(".nfo"), "episodedetails", fields, temp, number)
            else:
                write_nfo(target.with_suffix(".nfo"), "movie", video, temp)
            poster = folder / ("poster.jpg" if count > 1 else f"{stem}-poster.jpg")
            if not poster.exists():
                url = (video.get("thumbnail") or "").replace("http://", "https://", 1)
                if url.startswith("//"):
                    url = "https:" + url
                load_cover(dict(bvid=bvid, cover=url), temp, False)
                publish(temp / f"{bvid}.jpg", poster)
            if count > 1:
                thumb = season / f"{stem}-thumb.jpg"
                if not thumb.exists():
                    shutil.copyfile(poster, temp / thumb.name)
                    publish(temp / thumb.name, thumb)
    comments = cache / "comments.json"
    if not comments.exists():
        replies = {"ok": True, "data": []} if str(video.get("reply")) == "0" else cli("comments", bvid)
        save(comments, replies)
    return dict(bvid=bvid, files=files, comments=dict(path=str(comments), returned=len(read(comments)["data"]),
                                                     total=video.get("reply")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="BV 号或完整视频链接")
    parser.add_argument("--upper-path", type=Path, help="UP 主元数据根目录，默认使用媒体根目录下的 upper_face")
    parser.add_argument("--root", type=Path, default=PROJECT / "workspace/downloads", help="媒体根目录")
    parser.add_argument("--page", type=int, help="只下载指定分 P，缺省按链接 p 参数或全部分 P")
    args = parser.parse_args()
    try:
        output = download(args.root, args.source, args.page, upper_path=args.upper_path)
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired, httpx.HTTPError) as error:
        parser.exit(1, f"下载停止：{error}\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
