"""将 Markdown 笔记导出为内嵌图片、跟随系统明暗模式的离线 HTML。"""
import argparse
import base64
import binascii
import html
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from PIL import Image, UnidentifiedImageError


class ExportError(ValueError):
    def __init__(self, kind: str, message: str, hint: str | None = None,
                 details: dict | None = None):
        super().__init__(message)
        self.kind, self.hint, self.details = kind, hint, details


def write_atomic(path: Path, text: str) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


CSS = """
:root { color-scheme: light dark; --bg: #fff; --fg: #202124; --muted: #62666b;
  --line: #d9dde2; --panel: #f5f6f8; --link: #195eb8; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #191b1f; --fg: #e4e7ec; --muted: #a9afb9;
    --line: #41464f; --panel: #252930; --link: #8abaff; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 17px/1.8 system-ui, -apple-system, "Segoe UI", sans-serif;
  overflow-wrap: anywhere; }
main { max-width: 900px; margin: auto; padding: 32px 24px 64px; }
h1, h2, h3, h4 { line-height: 1.4; margin: 1.6em 0 .6em; }
h1 { font-size: 1.9em; } h2 { font-size: 1.45em; } h3 { font-size: 1.2em; }
a { color: var(--link); text-underline-offset: .18em; }
img { display: block; max-width: 100%; max-height: 80vh; height: auto;
  width: auto; margin: 1.3em auto; border-radius: 6px; object-fit: contain; }
p, ul, ol { margin: .8em 0; }
blockquote { margin: 1em 0; padding: .2em 1em; border-left: 3px solid var(--line);
  color: var(--muted); }
pre, code { font-family: ui-monospace, Consolas, monospace; background: var(--panel); }
code { padding: .1em .3em; border-radius: 3px; font-size: .9em; }
pre { padding: 16px; border-radius: 6px; overflow: auto; white-space: pre; }
pre code { padding: 0; }
table { display: block; max-width: 100%; overflow: auto; border-collapse: collapse;
  margin: 1.2em 0; }
th, td { border: 1px solid var(--line); padding: .5em .8em; text-align: left; min-width: 6em; }
th { background: var(--panel); }
hr { border: 0; border-top: 1px solid var(--line); margin: 2em 0; }
@media (max-width: 600px) { main { padding: 16px 16px 40px; } body { font-size: 16px; } }
@media print { :root { color-scheme: light; --bg: white; --fg: black;
  --muted: #444; --line: #ccc; --panel: #f5f5f5; --link: black; }
  main { max-width: none; padding: 0; } img { max-height: 90vh; }
  pre { white-space: pre-wrap; } }
"""


def _image_uri(src: str, base: Path) -> str:
    if src.startswith("data:"):
        try:
            header, payload = src.split(",", 1)
            if not header.startswith("data:image/") or not header.endswith(";base64"):
                raise ValueError("图片 data URI 必须使用 base64")
            raw = base64.b64decode(payload, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError(f"无效的内嵌图片：{exc}") from exc
    else:
        # Windows 盘符不是 URL scheme；相对路径始终基于 Markdown 所在目录。
        if len(src) > 2 and src[1] == ":" and src[2] in "/\\":
            path = Path(unquote(src))
        else:
            url = urlsplit(src)
            if url.scheme or url.netloc:
                raise ValueError(f"图片须为本地文件，不自动下载：{src}")
            if url.query or url.fragment:
                raise ValueError(f"图片路径中的 # 和 ? 请分别编码为 %23 和 %3F：{src}")
            path = base / unquote(url.path)
        raw = path.read_bytes()
    try:
        with Image.open(io.BytesIO(raw)) as image:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg",
                    "GIF": "image/gif", "WEBP": "image/webp"}.get(image.format)
            if mime is None:
                raise ValueError("仅支持 PNG、JPEG、GIF、WebP 图片")
            image.verify()
    except UnidentifiedImageError as exc:
        raise ValueError("无法识别图片；支持 PNG、JPEG、GIF、WebP") from exc
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def render_html(text: str, base: Path, fallback_title: str) -> tuple[str, int]:
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    env: dict = {}
    tokens = md.parse(text, env)
    title = fallback_title
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag == "h1":
            title = tokens[index + 1].content
            break
    cache: dict[str, str] = {}
    count = 0

    def embed(items):
        nonlocal count
        for token in items:
            if token.type == "image":
                src = token.attrGet("src") or ""
                if src not in cache:
                    cache[src] = _image_uri(src, base)
                token.attrSet("src", cache[src])
                token.attrSet("loading", "lazy")
                count += 1
            if token.children:
                embed(token.children)

    embed(tokens)
    body = md.renderer.render(tokens, md.options, env)
    document = (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">\n'
        f'<title>{html.escape(title)}</title>\n<style>{CSS}</style>\n</head>\n'
        f'<body>\n<main>\n{body}</main>\n</body>\n</html>\n'
    )
    return document, count


def export_html(markdown: Path, output: Path | None = None, *, force: bool = False) -> dict:
    source = markdown.expanduser().resolve()
    target = (output.expanduser() if output is not None else source.with_suffix(".html")).resolve()
    if target == source or target.suffix.lower() not in {".html", ".htm"}:
        raise ExportError("html-output-invalid", "输出须为独立的 .html 或 .htm 文件")
    if target.exists() and not force:
        raise ExportError("html-exists", f"HTML 已存在：{target}",
                       hint="如需重新导出，请添加 --force")
    try:
        text = source.read_text(encoding="utf-8-sig")
        document, count = render_html(text, source.parent, source.stem)
        target.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(target, document)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ExportError("html-export-failed", f"HTML 导出失败：{exc}",
                       hint="检查 UTF-8 Markdown 和本地图片路径；Markdown 未被修改。修复后重新运行导出脚本。",
                       details={"markdown": str(source), "output": str(target)}) from exc
    return {"path": str(target), "markdown": str(source), "images": count}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Markdown 转离线单文件 HTML")
    parser.add_argument("markdown", type=Path, help="UTF-8 Markdown 文件")
    parser.add_argument("-o", "--output", type=Path, help="默认在 Markdown 旁生成同名 HTML")
    parser.add_argument("--force", action="store_true", help="覆盖已有 HTML")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = export_html(args.markdown, args.output, force=args.force)
    except ExportError as exc:
        print(json.dumps({"ok": False, "error": {"kind": exc.kind,
              "message": str(exc), "hint": exc.hint, "details": exc.details}}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
