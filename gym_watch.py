#!/usr/bin/env python3
"""24時間ジムの新規出店を公式サイトの差分で検出し、LINEに通知する。

標準ライブラリのみ。チェーンごとの初回実行は基準線の保存だけで通知しない。
チェーン追加は CHAINS に1件足す。

mode:
  sitemap : sitemap(index可)からURLを集め、url_regexに合うものを店舗とみなす
  links   : 一覧ページのリンクからurl_regexに合うものを店舗とみなす
  rss     : RSS/RDFの記事タイトルがキーワードに合うものを新着として拾う
  top_news: トップ/お知らせページ内のリンクのうち、文言にキーワードを含むものを新着として拾う
  notice  : お知らせURLのうち、タイトルにキーワードを含むものだけ拾う
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state" / "seen.json"
HEALTH_FILE = ROOT / "state" / "watch_health.json"  # 読めなかったチェーン(daily_report.py がLINEに書く)
MAX_NOT_FOUND = 7  # 消えたページ(404)を何日続けて確認したら諦めるか
UA = "Mozilla/5.0 (compatible; gym-watch/1.0; +https://github.com/changechangekenji-art/gym-watch)"
JST = timezone(timedelta(hours=9))
MAX_LISTED = 30  # これを超える新規は構造変更の疑いとして件数だけ通知

CHAINS = [
    {
        "name": "エニタイムフィットネス", "mode": "sitemap",
        "sitemaps": ["https://www.anytimefitness.co.jp/sitemap.xml"],
        "child_match": r"page-sitemap\d*\.xml$",
        "url_regex": r"^https://www\.anytimefitness\.co\.jp/([a-z0-9_-]+)/$",
        "exclude": {"list", "business", "site", "privacy", "company", "mail_setting",
                    "news", "contact", "faq", "guide"},
        # sitemapに店舗以外のページが大量に混ざるため、新規URLだけタイトルで店舗か判定する
        "title_regex": r"店｜24時間営業のフィットネス",
    },
    {
        "name": "chocoZAP", "mode": "notice",
        "sitemaps": ["https://chocozap.jp/sitemap.xml"],
        "url_regex": r"^https://chocozap\.jp/info/\d+$",
        "title_keywords": ["オープン", "OPEN", "open"],
    },
    {
        "name": "ECOFIT24", "mode": "sitemap",
        "sitemaps": ["https://www.ecofit24.com/sitemap.xml"],
        "url_regex": r"^https://www\.ecofit24\.com/shop/([a-z0-9_-]+)/$",
        "exclude": {"search", "page"},
    },
    {
        "name": "ワールドプラスジム", "mode": "sitemap",
        "sitemaps": ["https://www.worldplus-gym.com/sitemap.xml"],
        "url_regex": r"^https://www\.worldplus-gym\.com/shop/([a-z0-9_-]+)\.html$",
        "exclude": {"area", "stations"},
    },
    {
        "name": "FIT PLACE24", "mode": "sitemap",
        "sitemaps": ["https://fitplace.jp/sitemap.xml"],
        "child_match": r"gyms-sitemap\d*\.xml$",
        "url_regex": r"^https://fitplace\.jp/.+/$",
        "exclude": set(),
    },
    {
        "name": "LifeFit", "mode": "sitemap",
        "sitemaps": ["https://lifefit.tech/sitemap.xml"],
        "url_regex": r"^https://lifefit\.tech/store/([a-z0-9_-]+)/?$",
        "exclude": {"area"},
    },
    {
        # fiteasy.jp / shops.fiteasy.jp はGitHub Actionsからのアクセスを403で拒否するため、PR TIMESで代替
        "name": "FIT-EASY(PR TIMES)", "mode": "rss",
        "feeds": ["https://prtimes.jp/companyrdf.php?company_id=99487"],
        "keywords": r"オープン|OPEN",
    },
    {
        "name": "FiT24(PR TIMES)", "mode": "rss",
        "feeds": ["https://prtimes.jp/companyrdf.php?company_id=75275"],
        "keywords": r"(?=.*(FiT24|FIT24))(?=.*オープン)",
    },
    {
        "name": "URBAN FIT24", "mode": "links",
        "pages": ["https://urbanfit.jp/gym_info/"],
        "url_regex": r"https://urbanfit\.jp/store/([a-z0-9_-]+)/",
        "exclude": set(),
    },
    {
        "name": "FiT24", "mode": "links",
        "pages": [f"https://www.fit24.jp/shop/{i:02d}/fit24/index.html" for i in range(1, 48)],
        "url_regex": r"https://www\.fit24\.jp/shop/([a-z0-9_-]+)\.html",
        "exclude": {"index"},
    },
    {
        # FiT24インドアゴルフ(24時間セルフ練習場)。都道府県別の一覧(未出店の県は404でも続行)から店舗ページを拾う
        "name": "FiT24インドアゴルフ", "mode": "links",
        "pages": [f"https://www.fit24.jp/shop/{i:02d}/indoorgolf/" for i in range(1, 48)],
        "url_regex": r"https://www\.fit24\.jp/shop/(indoorgolf_[a-z0-9_-]+)\.html",
        "exclude": set(),
    },
]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def sitemap_urls(url, child_match=None, depth=0):
    """sitemap/sitemapindexを再帰的に辿ってURL一覧を返す。"""
    root = ET.fromstring(fetch(url))
    locs = [e.text.strip() for e in root.iter() if e.tag.endswith("}loc") and e.text]
    if root.tag.endswith("sitemapindex") and depth < 3:
        out = []
        for c in locs:
            if child_match is None or re.search(child_match, c):
                out += sitemap_urls(c, child_match, depth + 1)
        return out
    return locs


def match_store(urls, chain):
    rx = re.compile(chain["url_regex"])
    out = set()
    for u in urls:
        m = rx.search(u) if chain["mode"] == "links" or chain.get("fallback_pages") else rx.match(u)
        if m:
            slug = m.group(1) if m.groups() else u
            if slug not in chain.get("exclude", set()):
                out.add(u.split("#")[0])
    return out


def page_links(page_urls):
    """一覧ページ群からリンクを集める。一部のページが失敗しても続行し、全滅のときだけ例外。"""
    links, ok, last = [], 0, None
    for p in page_urls:
        try:
            html = fetch(p)
        except Exception as e:
            last = e
            continue
        ok += 1
        links += [urljoin(p, h) for h in re.findall(r'href=["\']([^"\']+)["\']', html)]
        links += re.findall(r"https?://[^\s\"'<>]+", html)
    if not ok and last:
        raise last
    return links


def anchors(page_urls):
    """(絶対URL, 表示テキスト) の一覧。一部ページが失敗しても続行し、全滅のときだけ例外。"""
    out, ok, last = [], 0, None
    for p in page_urls:
        try:
            html = fetch(p)
        except Exception as e:
            last = e
            continue
        ok += 1
        for href, inner in re.findall(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip()[:100]
            if text:
                out.append((urljoin(p, href).split("#")[0], text))
    if not ok and last:
        raise last
    return out


def rss_items(feed_urls):
    """RSS/RDFから (link, title) を返す。全フィード失敗のときだけ例外。"""
    out, ok, last = [], 0, None
    for f in feed_urls:
        try:
            root = ET.fromstring(fetch(f).encode("utf-8"))
        except Exception as e:
            last = e
            continue
        ok += 1
        for it in root.iter():
            if it.tag.split("}")[-1] != "item":
                continue
            kv = {c.tag.split("}")[-1]: (c.text or "").strip() for c in it}
            if kv.get("link") and kv.get("title"):
                out.append((kv["link"], re.sub(r"\s+", " ", kv["title"])[:120]))
    if not ok and last:
        raise last
    return out


def collect(chain):
    if chain["mode"] == "rss":
        rx = re.compile(chain["keywords"], re.S)
        return {f"{u}\t{t}" for u, t in rss_items(chain["feeds"]) if rx.search(t)}
    if chain["mode"] == "top_news":
        rx = re.compile(chain["keywords"])
        return {f"{u}\t{t}" for u, t in anchors(chain["pages"]) if rx.search(t)}
    if chain["mode"] == "links":
        return match_store(page_links(chain["pages"]), chain)
    urls, err = [], None
    for s in chain["sitemaps"]:
        try:
            urls += sitemap_urls(s, chain.get("child_match"))
        except Exception as e:
            err = e
    found = match_store(urls, chain)
    if not found and chain.get("fallback_pages"):
        found = match_store(page_links(chain["fallback_pages"]), chain)
    if not found and err:
        raise err
    return found


def page_title(url):
    m = re.search(r"<title[^>]*>(.*?)</title>", fetch(url), re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def send_line(text):
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    user = os.environ.get("LINE_USER_ID")
    if not (token and user):
        print("LINE未設定のため通知スキップ(Secrets: LINE_CHANNEL_ACCESS_TOKEN, LINE_USER_ID)")
        return False
    chunks = [text[i:i + 4800] for i in range(0, len(text), 4800)][:5]
    for ch in chunks:
        body = json.dumps({"to": user, "messages": [{"type": "text", "text": ch}]}).encode()
        req = urllib.request.Request(
            "https://api.line.me/v2/bot/message/push", data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    return True


def main():
    if "--test-line" in sys.argv:
        ok = send_line("gym-watch テスト通知です。このメッセージが届けばLINE設定は完了です。")
        print("送信OK" if ok else "送信できませんでした")
        return 0 if ok else 1
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    health = json.loads(HEALTH_FILE.read_text()) if HEALTH_FILE.exists() else {}
    not_found = health.get("not_found", {})
    report, errors, counts, unread = [], [], [], []
    for chain in CHAINS:
        name = chain["name"]
        try:
            current = collect(chain)
        except Exception as e:  # 1チェーンの失敗で他を止めない
            errors.append(f"{name}: 取得失敗 ({e})")
            unread.append(name)
            continue
        if not current and chain["mode"] not in ("top_news", "rss"):
            errors.append(f"{name}: 店舗URLが0件。URLパターンの見直しが必要です")
            unread.append(name)
            continue
        if name not in state:
            state[name] = sorted(current)
            counts.append(f"{name}: 初回 {len(current)}件を基準保存")
            continue
        new = sorted(current - set(state[name]))
        found, failed = [], set()
        for u in new:
            if chain["mode"] == "notice":
                try:
                    t = page_title(u)
                except Exception as e:
                    if isinstance(e, urllib.error.HTTPError) and e.code in (404, 410):
                        not_found[u] = not_found.get(u, 0) + 1
                        if not_found[u] >= MAX_NOT_FOUND:
                            not_found.pop(u)  # 既読にして、以後は読みに行かない
                            continue
                    errors.append(f"{name}: {u} のタイトル取得失敗 ({e})")
                    failed.add(u)  # 次回再試行
                    continue
                not_found.pop(u, None)
                if any(k in t for k in chain["title_keywords"]):
                    found.append((t, u))
            elif chain["mode"] in ("top_news", "rss"):
                url, text = u.split("\t", 1)
                found.append((text, url))
            elif chain.get("title_regex"):
                try:
                    t = page_title(u)
                except Exception as e:
                    errors.append(f"{name}: {u} のタイトル取得失敗 ({e})")
                    failed.add(u)
                    continue
                if re.search(chain["title_regex"], t):
                    found.append((t.split("｜")[0], u))
            else:
                found.append((u.rstrip("/").rsplit("/", 1)[-1], u))
        state[name] = sorted((set(state[name]) | set(new)) - failed)
        counts.append(f"{name}: 現在{len(current)}件 / 新規{len(found)}件")
        if len(found) > MAX_LISTED:
            report.append(f"■{name}: {len(found)}件を一度に検出。サイト構造の変更の可能性があります")
        else:
            report += [f"■{name} {label}\n{u}" for label, u in found]

    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n")

    HEALTH_FILE.write_text(json.dumps({
        "date": datetime.now(JST).date().isoformat(), "unread": unread, "not_found": not_found,
    }, ensure_ascii=False, indent=1) + "\n")

    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    md = [f"## ジム新規出店チェック ({now})", ""]
    md += [r.replace("\n", " ") for r in report] or ["新規出店の候補はありませんでした。"]
    md += ["", "### チェーン別"] + [f"- {c}" for c in counts]
    if errors:
        md += ["", "### 警告"] + [f"- {e}" for e in errors]
    text = "\n".join(md) + "\n"
    print(text)
    (ROOT / "latest_report.md").write_text(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)

    # LINEへの報告は daily_report.py が1日1回まとめて行う
    return 1 if len(errors) >= len(CHAINS) else 0


if __name__ == "__main__":
    sys.exit(main())
