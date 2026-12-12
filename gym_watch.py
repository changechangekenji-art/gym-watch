#!/usr/bin/env python3
"""ジムチェーンの新規出店を公式サイトのsitemapの差分で検出する。

標準ライブラリのみ。初回実行(状態なし)は基準線の保存だけで、通知しない。
チェーンを足すには CHAINS に1件追加する。
"""
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATE_FILE = Path(__file__).parent / "state" / "seen.json"
UA = "gym-watch/1.0 (+https://github.com/changechangekenji-art/gym-watch)"
JST = timezone(timedelta(hours=9))

# mode "store_slug": 店舗ページがsitemapに載るチェーン。除外パス以外の1階層URLを店舗とみなす。
# mode "notice"   : お知らせページから「オープン」を含むタイトルだけ拾うチェーン。
CHAINS = [
    {
        "name": "エニタイムフィットネス",
        "mode": "store_slug",
        "sitemap_index": "https://www.anytimefitness.co.jp/sitemap.xml",
        "child_match": r"page-sitemap\d*\.xml$",
        "url_regex": r"^https://www\.anytimefitness\.co\.jp/([a-z0-9_-]+)/$",
        "exclude_slugs": {
            "list", "business", "site", "privacy", "company", "mail_setting",
            "wp-content", "news", "contact", "faq", "guide",
        },
    },
    {
        "name": "chocoZAP",
        "mode": "notice",
        "sitemap": "https://chocozap.jp/sitemap.xml",
        "url_regex": r"^https://chocozap\.jp/info/\d+$",
        "title_keywords": ["オープン", "OPEN", "open"],
    },
]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def sitemap_urls(xml_text):
    root = ET.fromstring(xml_text)
    return [e.text.strip() for e in root.iter() if e.tag.endswith("}loc") and e.text]


def collect(chain):
    """現在のキー(URL)集合を返す。"""
    rx = re.compile(chain["url_regex"])
    if chain["mode"] == "store_slug":
        children = [u for u in sitemap_urls(fetch(chain["sitemap_index"]))
                    if re.search(chain["child_match"], u)]
        urls = []
        for c in children:
            urls += sitemap_urls(fetch(c))
        out = set()
        for u in urls:
            m = rx.match(u)
            if m and m.group(1) not in chain["exclude_slugs"]:
                out.add(u)
        return out
    return {u for u in sitemap_urls(fetch(chain["sitemap"])) if rx.match(u)}


def page_title(url):
    m = re.search(r"<title[^>]*>(.*?)</title>", fetch(url), re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def main():
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    report, errors = [], []
    for chain in CHAINS:
        name = chain["name"]
        try:
            current = collect(chain)
        except Exception as e:  # 1チェーンの失敗で他を止めない
            errors.append(f"{name}: 取得失敗 ({e})")
            continue
        if not current:
            errors.append(f"{name}: 0件でした。サイト構造が変わった可能性があります")
            continue
        if name not in state:
            state[name] = sorted(current)
            print(f"[{name}] 初回: {len(current)}件を基準として保存(通知なし)")
            continue
        new = sorted(current - set(state[name]))
        found = []
        for u in new:
            if chain["mode"] == "notice":
                try:
                    t = page_title(u)
                except Exception as e:
                    errors.append(f"{name}: {u} のタイトル取得失敗 ({e})")
                    continue  # 状態に入れず次回再試行
                if any(k in t for k in chain["title_keywords"]):
                    found.append((t, u))
            else:
                found.append((u.rstrip("/").rsplit("/", 1)[-1], u))
        # 取得に失敗していないURLだけ既知にする
        failed = {u for u in new if any(u in e for e in errors)}
        state[name] = sorted((set(state[name]) | set(new)) - failed)
        print(f"[{name}] 現在{len(current)}件 / 新規URL{len(new)}件 / 新規出店候補{len(found)}件")
        for label, u in found:
            report.append(f"- **{name}**: {label} {u}")

    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n")

    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    lines = [f"## ジム新規出店チェック ({now})", ""]
    lines += report or ["新規出店の候補はありませんでした。"]
    if errors:
        lines += ["", "### 警告"] + [f"- {e}" for e in errors]
    text = "\n".join(lines) + "\n"
    print(text)
    Path(__file__).parent.joinpath("latest_report.md").write_text(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text)
    return 1 if errors and len(errors) >= len(CHAINS) else 0


if __name__ == "__main__":
    sys.exit(main())
