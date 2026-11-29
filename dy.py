#!/usr/bin/env python3
"""抖音公开数据小工具（只读、低频、仅公开信息）。

命令：
    python dy.py meta <分享链接>            解析单条视频的公开元数据
    python dy.py analyze <csv> [--html 输出] 分析本地采集数据
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------- meta
def fetch(url: str, timeout: int = 15) -> str:
    """取一个公开页面（跟随重定向），返回 HTML 文本。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def pick(pattern: str, html: str) -> str:
    m = re.search(pattern, html, re.S | re.I)
    return m.group(1).strip() if m else ""


def parse_meta(html: str) -> dict:
    """从页面里提取公开元数据；拿不到就留空，不抛异常。"""
    data = {
        "title": pick(r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', html)
        or pick(r"<title>([^<]*)</title>", html),
        "description": pick(r'<meta[^>]+property="og:description"[^>]+content="([^"]*)"', html),
        "cover": pick(r'<meta[^>]+property="og:image"[^>]+content="([^"]*)"', html),
        "author": "",
        "likes": "",
        "comments": "",
        "shares": "",
    }

    # 页面内嵌的 RENDER_DATA（URL 编码的 JSON）里通常有统计字段，能拿到就补上
    blob = pick(r'<script[^>]+id="RENDER_DATA"[^>]*>(.*?)</script>', html)
    if blob:
        from urllib.parse import unquote

        try:
            payload = json.loads(unquote(blob))
        except Exception:
            payload = None
        if payload:
            text = json.dumps(payload, ensure_ascii=False)

            def stat(key: str) -> str:
                m = re.search(rf'"{key}":\s*(\d+)', text)
                return m.group(1) if m else ""

            data["likes"] = stat("digg_count")
            data["comments"] = stat("comment_count")
            data["shares"] = stat("share_count")
            author = re.search(r'"nickname":"([^"]+)"', text)
            if author:
                data["author"] = author.group(1)

    return {k: v for k, v in data.items() if v}


def cmd_meta(url: str) -> int:
    print(f"→ 请求：{url}")
    try:
        html = fetch(url)
    except urllib.error.HTTPError as e:
        print(f"× HTTP {e.code}：页面拒绝访问（可能是风控或链接失效）")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"× 请求失败：{e}")
        return 1

    info = parse_meta(html)
    if not info:
        print("× 没能从页面里解析出公开信息（抖音可能改版了）")
        return 1

    print(f"\n页面大小：{len(html)} 字符\n")
    for key, label in (
        ("title", "标题"),
        ("author", "作者"),
        ("description", "描述"),
        ("likes", "点赞"),
        ("comments", "评论"),
        ("shares", "分享"),
        ("cover", "封面"),
    ):
        if info.get(key):
            print(f"  {label}: {info[key]}")
    return 0


# ------------------------------------------------------------- analyze
def load_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def to_int(v: str) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def cmd_analyze(path: Path, html_out: str | None) -> int:
    if not path.exists():
        print(f"× 找不到文件：{path}")
        return 1

    rows = load_rows(path)
    if not rows:
        print("× CSV 是空的")
        return 1

    series = []
    for r in rows:
        d = (r.get("date") or "").strip()
        if not d:
            continue
        series.append(
            {
                "date": d,
                "plays": to_int(r.get("plays", "0")),
                "likes": to_int(r.get("likes", "0")),
                "comments": to_int(r.get("comments", "0")),
                "shares": to_int(r.get("shares", "0")),
            }
        )
    series.sort(key=lambda x: x["date"])

    total_plays = sum(x["plays"] for x in series)
    total_likes = sum(x["likes"] for x in series)
    peak = max(series, key=lambda x: x["plays"])
    like_rate = (total_likes / total_plays * 100) if total_plays else 0

    print(f"数据点：{len(series)} 天（{series[0]['date']} ~ {series[-1]['date']}）")
    print(f"总播放：{total_plays:,}")
    print(f"总点赞：{total_likes:,}")
    print(f"平均点赞率：{like_rate:.2f}%")
    print(f"单日峰值：{peak['date']}（{peak['plays']:,} 播放）")

    # 逐日增长
    print("\n逐日变化：")
    prev = None
    for x in series:
        delta = "" if prev is None else f"  ({x['plays'] - prev:+,})"
        print(f"  {x['date']}  播放 {x['plays']:>8,}  点赞 {x['likes']:>6,}{delta}")
        prev = x["plays"]

    # 简单柱状图
    max_plays = max(x["plays"] for x in series) or 1
    print("\n播放量分布：")
    for x in series:
        bar = "█" * max(1, round(x["plays"] / max_plays * 40))
        print(f"  {x['date']} {bar}")

    if html_out:
        write_html(series, html_out)
        print(f"\n已生成图表：{html_out}")
    return 0


def write_html(series: list[dict], out: str) -> None:
    max_plays = max((x["plays"] for x in series), default=1) or 1
    bars = "\n".join(
        f'<div class="row"><span class="d">{x["date"]}</span>'
        f'<span class="b" style="width:{x["plays"] / max_plays * 100:.1f}%"></span>'
        f'<span class="v">{x["plays"]:,}</span></div>'
        for x in series
    )
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>抖音数据趋势</title>
<style>
body{{background:#0f1115;color:#e6e8ee;font:14px/1.6 "Microsoft YaHei",sans-serif;padding:32px}}
h1{{font-size:20px;font-weight:600}} .row{{display:flex;align-items:center;gap:10px;margin:6px 0}}
.d{{width:96px;color:#8b93a7}} .b{{height:16px;background:#fe2c55;border-radius:3px;min-width:2px}}
.v{{color:#c7ccd8;font-variant-numeric:tabular-nums}}
</style></head><body>
<h1>抖音数据趋势（{series[0]['date']} ~ {series[-1]['date']}）</h1>
{bars}
</body></html>"""
    Path(out).write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="抖音公开数据小工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_meta = sub.add_parser("meta", help="解析单条分享链接的公开元数据")
    p_meta.add_argument("url")

    p_an = sub.add_parser("analyze", help="分析本地 CSV 数据")
    p_an.add_argument("csv")
    p_an.add_argument("--html", dest="html_out", default=None)

    args = ap.parse_args()
    if args.cmd == "meta":
        return cmd_meta(args.url)
    return cmd_analyze(Path(args.csv), args.html_out)


if __name__ == "__main__":
    sys.exit(main())
