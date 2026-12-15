"""Render the four bili-sync NFO documents from Bilibili metadata."""

from datetime import datetime, timedelta, timezone
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape


BEIJING = timezone(timedelta(hours=8))


def timestamp(value):
    if value in (None, "", 0, "0"):
        return ""
    return datetime.fromtimestamp(int(value), BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def uppers(fields):
    staff = fields.get("staff")
    if not staff:
        mid = str(fields.get("mid") or "")
        if not mid:
            return
        name = (fields.get("author") or "").removesuffix(f" (mid: {mid})")
        staff = [dict(mid=mid, name=name, face=fields.get("face"))]
    for member in staff:
        mid = str(member["mid"])
        if not re.fullmatch(r"[1-9][0-9]*", mid):
            raise ValueError("无效的 UP 主 MID")
        role = member.get("name") or ""
        if member.get("title"):
            role += f"「{member['title']}」"
        yield mid, role, member.get("face") or ""


def text(value):
    return escape(str(value), {'"': "&quot;", "'": "&apos;"})


def render(kind, fields, episode=None):
    lines = ['<?xml version="1.0" encoding="utf-8" standalone="yes"?>', f"<{kind}>"]
    if kind in ("movie", "tvshow"):
        bvid = text(fields["bvid"])
        intro = (fields.get("description") or "").replace("]]>", "]]]]><![CDATA[>")
        plot = f'原始视频：<a href="https://www.bilibili.com/video/{bvid}/">{bvid}</a><br/><br/>{intro}'
        lines.extend([f"    <plot><![CDATA[{plot}]]></plot>", "    <outline/>",
                      f"    <title>{text(fields['title'])}</title>"])
        for mid, role, face in uppers(fields):
            lines.extend(["    <actor>", f"        <name>{mid}</name>",
                          f"        <role>{text(role)}</role>", f"        <thumb>{text(face)}</thumb>",
                          "    </actor>"])
        date = timestamp(fields.get("fav_time")) or timestamp(fields.get("pubdate_ts"))
        lines.append(f"    <year>{date[:4]}</year>")
        for tag in fields.get("tags") or []:
            name = tag.get("tag_name") if isinstance(tag, dict) else tag
            if name:
                lines.append(f"    <genre>{text(name)}</genre>")
        lines.extend([f'    <uniqueid type="bilibili">{bvid}</uniqueid>',
                      f"    <premiered>{date[:10]}</premiered>"])
    elif kind == "episodedetails":
        lines.extend(["    <plot/>", "    <outline/>", f"    <title>{text(fields['title'])}</title>",
                      "    <season>1</season>", f"    <episode>{int(episode)}</episode>"])
    elif kind == "person":
        mid = text(fields["mid"])
        lines.extend(["    <plot/>", "    <outline/>", "    <lockdata>false</lockdata>",
                      f"    <dateadded>{timestamp(fields.get('pubdate_ts'))}</dateadded>",
                      f"    <title>{mid}</title>", f"    <sorttitle>{mid}</sorttitle>"])
    else:
        raise ValueError(f"未知 NFO 类型：{kind}")
    lines.append(f"</{kind}>")
    document = "\n".join(lines)
    try:
        ET.fromstring(document)
    except ET.ParseError as error:
        raise ValueError(f"无效的 {kind} NFO：{error}") from error
    return document
