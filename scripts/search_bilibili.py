"""Collect OpenCLI video search pages into a stable, topic-local shortlist."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def search(keyword, page):
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise ValueError("未找到 npm")
    if sys.platform == "win32" and re.search(r'[&|<>^%!"]', keyword):
        raise ValueError("Windows 下请避免在关键词中使用命令行特殊字符")
    command = [npm, "run", "-s", "opencli", "--", "bilibili", "search", keyword,
               "--type", "video", "--page", str(page), "--limit", "20", "--window", "background"]
    result = subprocess.run(command, stdout=subprocess.PIPE, timeout=90)
    if result.returncode:
        raise ValueError(f"OpenCLI 搜索失败：{keyword}，退出码 {result.returncode}")
    return json.loads(result.stdout)


def video_id(item):
    match = re.search(r"(?:^|/video/)(BV[0-9A-Za-z]{10})(?:[/?#]|$)",
                      item.get("bvid") or item.get("url") or "")
    return match[1] if match else None


def collect(root, keywords, page=1, offline=False, refresh=False, limit=20):
    cache = root / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    target = root / "candidates.json"
    previous = read(target) if target.exists() else {}
    batches = {(entry["keyword"], entry["page"]): entry for entry in previous.get("queries", [])}
    videos = {}
    keywords = list(dict.fromkeys(keywords))
    seen = {}
    exhausted = set()
    requested = False

    def register(keyword, page, count):
        if (keyword, page) in batches:
            entry = batches[keyword, page]
            entry["limit"] = max(entry.get("limit", 20), count)
            return
        digest = hashlib.sha256(keyword.encode()).hexdigest()[:16]
        name = f"search-{digest}-{page}.json"
        if page == 1 and not refresh and not (cache / name).exists():
            old_name = keyword + ".json"
            if old_name in {path.name for path in cache.glob("*.json")}:
                name = old_name
        batches[keyword, page] = dict(keyword=keyword, page=page, file=name, limit=count)

    def load_page(term, part):
        nonlocal requested
        entry = batches[term, part]
        path = cache / entry["file"]
        if path.resolve().parent != cache.resolve():
            raise ValueError("非法缓存路径")
        fetch = not path.exists() or (refresh and term in keywords and part == page)
        if fetch:
            if offline or term not in keywords:
                raise ValueError(f"缺少缓存：{path}")
            if requested:
                time.sleep(5)
            response = search(term, part)
            requested = True
        else:
            response = read(path)
        if not isinstance(response, dict) or response.get("ok") is not True or not isinstance(response.get("data"), list):
            raise ValueError(f"搜索响应异常：{term} 第 {part} 页")
        ids = seen.setdefault(term, set())
        page_ids = set()
        for rank, item in enumerate(response["data"], 1):
            if not isinstance(item, dict):
                raise ValueError(f"不是视频搜索结果：{term} 第 {part} 页")
            bvid = video_id(item)
            if not bvid:
                continue
            if "title" not in item:
                raise ValueError(f"缺少视频标题：{term} 第 {part} 页")
            page_ids.add(bvid)
            source = dict(keyword=term, page=part, rank=item.get("rank", rank))
            video = videos.setdefault(bvid, dict(item, bvid=bvid, sources=[]))
            video["sources"].append(source)
        if fetch:
            save(path, response)
        if not response["data"] or (page_ids and page_ids <= ids):
            exhausted.add(term)
        ids.update(page_ids)

    for term in keywords:
        register(term, page, limit)
    goal = sum(entry.get("limit", 20) for entry in batches.values())
    for term, part in sorted(batches, key=lambda key: key[1]):
        load_page(term, part)
    max_pages = (limit + 19) // 20 + 5
    for part in range(page + 1, page + max_pages):
        if len(videos) >= goal or all(term in exhausted for term in keywords):
            break
        for term in keywords:
            if len(videos) >= goal:
                break
            if term in exhausted or (term, part) in batches:
                continue
            register(term, part, 0)
            if offline and not (cache / batches[term, part]["file"]).exists():
                del batches[term, part]
                continue
            load_page(term, part)

    retained = [row["bvid"] for row in previous.get("candidates", []) if row["bvid"] in videos]
    ordered = list(dict.fromkeys([*retained, *videos]))
    candidates = [videos[bvid] for bvid in ordered[:goal]]
    output = dict(queries=list(batches.values()), goal=goal, total=len(candidates), candidates=candidates)
    save(target, output)
    return output


def format_candidate(item):
    timestamp = item.get("pubdate_ts")
    published = "-"
    if timestamp:
        published = datetime.fromtimestamp(timestamp, timezone(timedelta(hours=8))).date()
    duration = item.get("duration") or "-"
    if ":" in duration:
        duration = ":".join(part.zfill(2) for part in duration.split(":"))
    hits = len({source["keyword"] for source in item["sources"]})
    title = " ".join(item["title"].splitlines())
    return (
        f"{item['bvid']} | {duration} | {published} | 播放{item.get('plays', '-')} | "
        f"收藏{item.get('favorites', '-')} | {item.get('author') or '-'} | 命中{hits}词\n{title}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="课题工作目录")
    parser.add_argument("keywords", nargs="+")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--limit", type=int, default=20, help="每个关键词的去重候选目标数（默认 20）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    if args.page < 1 or args.limit < 1 or not all(term.strip() for term in args.keywords):
        parser.error("页码和数量必须大于 0，关键词不能为空")
    try:
        result = collect(args.root, [term.strip() for term in args.keywords], args.page,
                         args.offline, args.refresh, args.limit)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")
    rows = result["candidates"]
    print(f"去重后 {result['total']}/{result['goal']} 条待核验")
    for item in rows:
        print(format_candidate(item))


if __name__ == "__main__":
    main()
