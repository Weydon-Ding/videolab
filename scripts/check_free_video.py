"""Check an OpenCLI bilibili video response before further processing."""

import argparse
import json
from pathlib import Path
import sys


def check_video(response):
    if not isinstance(response, dict) or response.get("ok") is not True:
        return 2
    rows = response.get("data")
    if not isinstance(rows, list):
        return 2
    fields = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("field"), str):
            return 2
        if row["field"] in fields:
            return 2
        fields[row["field"]] = row.get("value")
    flags = [str(fields.get(key)).strip().lower() for key in ("requires_payment", "pay_preview")]
    if fields.get("payment_type") or any(flag in ("true", "1") for flag in flags):
        return 1
    if fields.get("payment_type") != "" or not all(flag in ("false", "0") for flag in flags):
        return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, help="Cached JSON (default: stdin)")
    args = parser.parse_args()
    try:
        raw = args.file.read_bytes() if args.file else sys.stdin.buffer.read()
        status = check_video(json.loads(raw))
    except (ValueError, OSError):
        status = 2
    print(("free", "paid_or_preview", "unknown")[status])
    return status


if __name__ == "__main__":
    sys.exit(main())
