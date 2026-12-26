#!/usr/bin/env python3
"""FIT PLACE24 と JOYFIT の公式サイトから、新店・閉店の予定を state/fit24_openings.json(公式の一覧)に取り込む。

- FIT PLACE24: トップの「NEW」店舗を開き、都道府県とグランドオープン日を読む。
- JOYFIT: サイトの記事一覧(sitemap)から閉店・開店の告知を拾う。一覧に増えた店舗は新店とする。1日1回だけ。
失敗は state/official_health.json に記録する。--dry-run は保存せず表示する。
"""
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

OUT = "state/fit24_openings.json"
SLUGS = "state/joyfit_stores.json"
HEALTH = "state/official_health.json"
JST = datetime.timezone(datetime.timedelta(hours=9))
TODAY = datetime.datetime.now(JST).date()
UA = "Mozilla/5.0 (compatible; gym-watch/1.0; +https://github.com/changechangekenji-art/gym-watch)"
DATE_RE = re.compile(r"(?:(20\d\d)\s*[年/.]\s*)?(\d{1,2})\s*[月/]\s*(\d{1,2})")


def read(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def write(path, data):
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def to_date(m, base):
    """年が無ければ、告知日 base 以降で最初の日付とみなす。"""
    try:
        d = datetime.date(int(m.group(1) or base.year), int(m.group(2)), int(m.group(3)))
        return d if m.group(1) or d >= base else d.replace(year=d.year + 1)
    except ValueError:
        return None


def fitplace(shops):
    from playwright.sync_api import sync_playwright
    found = {}
    with sync_playwright() as p:
        br = p.chromium.launch()
        page = br.new_page(locale="ja-JP")
        page.goto("https://fitplace.jp/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        links = page.eval_on_selector_all('a[href*="/gyms/"]', "e=>e.map(a=>[a.href,a.innerText.replace(/\\s+/g,'')])")
        stores = {u: t for u, t in links if t.endswith("NEW")}
        if not stores:
            raise RuntimeError("NEW表示の店舗が0件")
        for url, label in stores.items():
            name = label.split("(")[0].split("（")[0]
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
            text = page.inner_text("body")
            pref = re.search(r"店舗一覧\s*>\s*(\S+?[都道府県])\s*>", text)
            m = re.search(r"(\d{1,2}/\d{1,2})\s*[（(][^)）]{1,3}[)）]\s*(?:\d{1,2}:\d{2}\s*)?に?\s*グランドオープン", text)
            key = f"FIT PLACE24|{name}"
            opening = f"{m.group(1)} OPEN" if m else shops.get(key, {}).get("open", "NEW掲載中")
            found[key] = {"chain": "FIT PLACE24", "name": name, "pref": pref.group(1) if pref else "",
                          "kind": "開店", "open": opening, "url": url}
        br.close()
    return found


def joyfit_stores(top):
    stores, pref = {}, ""
    for m in re.finditer(r'pref_cd\[\]=[^>]*>\s*([^<]+?[都道府県])\s*</a>|<li class="[^"]*"><a href="(https://joyfit\.jp/[a-z0-9_-]+/)">\s*([^<]+?)\s*</a>', top):
        if m.group(1):
            pref = m.group(1).strip()
        else:
            stores[m.group(2)] = {"name": html.unescape(m.group(3)).strip(), "pref": pref}
    return stores


def find_date(body, words):
    """閉店・開店の日付を、確かな書き方から順に探す。"""
    for pattern in (DATE_RE.pattern + r"[^。]{0,20}をも(?:ちまして|って)",   # 「2月18日(木)をもちまして」
                    r"(?:閉店日|閉館日|営業終了日|オープン日)[】\s:：]{0,5}" + DATE_RE.pattern,
                    f"(?:{words})[^0-9。]{{0,15}}" + DATE_RE.pattern,
                    DATE_RE.pattern + f"[^。]{{0,20}}(?:{words})(?!のお知らせ)"):
        m = re.search(pattern, body)
        if m:
            return m
    return None


def joyfit_posts(url):
    """1店舗の直近180日の記事から、これから先の閉店・開店の告知を返す。取得失敗は None。"""
    after = (TODAY - datetime.timedelta(days=180)).isoformat() + "T00:00:00"
    try:
        posts = json.loads(fetch(f"{url}wp-json/wp/v2/posts?per_page=30&after={after}&_fields=date,link,title,content"))
    except Exception as e:
        if "--dry-run" in sys.argv:
            print("FEEDERR", url, type(e).__name__, str(e)[:100])
        return url, None
    out = []
    for p in posts:
        title = html.unescape(p["title"]["rendered"]).strip()
        closing = re.search(r"閉店|閉館|営業終了", title)
        opening = re.search(r"グランドオープン|NEW\s*OPEN|新規オープン", title, re.I)
        if not (closing or opening) or re.search(r"リニューアル|周年|年末年始|閉館時間|営業時間|時間変更", title):
            continue
        posted = datetime.date.fromisoformat(p["date"][:10])
        body = re.sub(r"<[^>]+>|\s+", " ", html.unescape(p["content"]["rendered"]))
        words = "閉店日|閉館日|営業終了日|閉店|営業終了" if closing else "グランドオープン|オープン日"
        hit = find_date(body, words) or DATE_RE.search(title)
        d = to_date(DATE_RE.search(hit.group(0)), posted) if hit else None
        if "--dry-run" in sys.argv and hit:
            i = max(body.find(hit.group(0)) - 60, 0)
            print("HIT", url.split("/")[3], body[i:i + 150])
        if d and d < TODAY:
            continue
        out.append(("閉店" if closing else "開店", d, title, p["link"]))
    return url, out


def joyfit():
    stores = joyfit_stores(fetch("https://joyfit.jp/"))
    if len(stores) < 100:
        raise RuntimeError(f"店舗一覧が{len(stores)}件しか読めない")
    known = read(SLUGS, None)
    found = {}
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(joyfit_posts, stores))
    failed = sum(1 for _, r in results if r is None)
    if failed > len(stores) // 3:
        raise RuntimeError(f"お知らせ取得に{failed}件失敗")
    for url, posts in results:
        s = stores[url]
        for kind, d, title, link in posts or []:
            key = f"JOYFIT|{s['name']}" + ("" if kind == "開店" else "|閉店")
            when = f"{d.year}/{d.month}/{d.day}" if d else "日付未確認"
            # 同じ店の告知が複数あるときは、日付が読めたものを優先する
            if key not in found or (d and found[key]["open"].startswith("日付未確認")):
                found[key] = {"chain": "JOYFIT", "name": s["name"], "pref": s["pref"], "kind": kind,
                              "open": f"{when} {'OPEN' if kind == '開店' else '閉店'}", "url": link}
    print(f"JOYFIT 取得失敗{failed}件")
    if known is not None:
        for url in stores.keys() - set(known):
            s = stores[url]
            found.setdefault(f"JOYFIT|{s['name']}", {"chain": "JOYFIT", "name": s["name"], "pref": s["pref"],
                                                    "kind": "開店", "open": "新規掲載", "url": url})
    print(f"JOYFIT 店舗{len(stores)}件 / 予定{len(found)}件")
    return found, sorted(set(stores) | set(known or []))


def main():
    dry = "--dry-run" in sys.argv
    data = read(OUT, {"shops": {}})
    health = read(HEALTH, {})
    for name in ("FIT PLACE24", "JOYFIT"):
        if name == "JOYFIT" and not dry and health.get("joyfit_ok") == TODAY.isoformat():
            continue
        try:
            slugs = None
            if name == "JOYFIT":
                found, slugs = joyfit()
            else:
                found = fitplace(data["shops"])
            print(f"{name}: {len(found)}件")
            if dry:
                for v in found.values():
                    print("ITEM", json.dumps(v, ensure_ascii=False))
                continue
            data["shops"].update(found)
            if slugs:
                write(SLUGS, slugs)
                health["joyfit_ok"] = TODAY.isoformat()
            health.pop(name, None)
        except Exception as e:
            health[name] = f"{type(e).__name__}: {str(e)[:200]}"
            print(f"{name} 失敗: {health[name]}")
    if not dry:
        write(OUT, data)
        write(HEALTH, health)
        errors = {k: v for k, v in health.items() if k != "joyfit_ok"}
        if errors:  # 定期タスクの自己修復は fiteasy_health.json を見るので、そこにも記録する
            fe = read("state/fiteasy_health.json", {"fail_count": 0})
            if not fe.get("fail_count"):
                fe.update({"fail_count": 1, "last_error": f"FiT24以外の公式サイト(official_watch.py): {errors}"})
                write("state/fiteasy_health.json", fe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
