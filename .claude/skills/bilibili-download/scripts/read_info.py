"""Read selected fields and a comment page without dumping yt-dlp's full infojson."""

import argparse
import json
from pathlib import Path
import re
import sys


VIDEO_FIELDS = ("id", "title", "webpage_url", "uploader", "uploader_id", "upload_date",
                "duration", "view_count", "like_count", "comment_count", "tags", "chapters")
COMMENT_FIELDS = ("id", "parent", "author", "author_id", "timestamp", "like_count", "text")


def entries(document):
    if not isinstance(document, dict):
        raise ValueError("infojson 必须为 JSON 对象")
    if isinstance(document.get("entries"), list):
        for entry in document["entries"]:
            if entry is not None:
                yield from entries(entry)
    else:
        yield document


def summarize(documents, *, offset=0, limit=20, description_limit=2000):
    if offset < 0 or not 0 <= limit <= 200 or description_limit < 0:
        raise ValueError("分页参数超出范围")
    videos, articles, comments, seen_comments = {}, {}, [], set()
    for document in documents:
        for info in entries(document):
            video_id = str(info.get("id") or info.get("webpage_url") or info.get("url") or "unknown")
            article_id = re.sub(r"_p\d+$", "", video_id)
            video = {name: info[name] for name in VIDEO_FIELDS if name in info}
            description = str(info.get("description") or "")
            video.update(description=description[:description_limit],
                         description_truncated=len(description) > description_limit,
                         subtitle_languages=list((info.get("subtitles") or {}).keys()))
            previous = videos.get(video_id, {})
            if len(video) > len(previous) or not previous:
                videos[video_id] = video
            article = articles.setdefault(article_id, {
                "id": article_id, "comment_count_reported": None,
                "comments_field_present": False, "comments_fetched_unique": 0,
            })
            if info.get("comment_count") is not None:
                article["comment_count_reported"] = info["comment_count"]
            article["comments_field_present"] |= "comments" in info
            for row in info.get("comments") or []:
                if not isinstance(row, dict):
                    continue
                key = (article_id, str(row["id"])) if row.get("id") is not None else None
                if key is not None:
                    if key in seen_comments:
                        continue
                    seen_comments.add(key)
                comments.append({"article_id": article_id,
                                 **{name: row[name] for name in COMMENT_FIELDS if name in row}})
                article["comments_fetched_unique"] += 1
    page = comments[offset:offset + limit]
    return {"videos": list(videos.values()), "articles": list(articles.values()),
            "comments": {"offset": offset, "shown": len(page), "available_unique": len(comments),
                         "has_more": offset + len(page) < len(comments), "items": page},
            "scope": "本地文件中已提取的评论；分页不限制网络抓取量，也不保证平台评论完整"}


def load(path):
    raw = path.read_bytes()
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return json.loads(raw.decode(encoding))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--comments-offset", type=int, default=0)
    parser.add_argument("--comments-limit", type=int, default=20, help="展示 0–200 条；0 只看元信息")
    parser.add_argument("--description-limit", type=int, default=2000)
    args = parser.parse_args(argv)
    try:
        result = summarize([load(path) for path in args.files], offset=args.comments_offset,
                           limit=args.comments_limit, description_limit=args.description_limit)
    except (OSError, ValueError, TypeError, AttributeError):
        print(json.dumps({"ok": False, "error": "文件不可读、JSON 格式无效或分页参数超出范围"},
                         ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
