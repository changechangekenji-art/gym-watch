#!/usr/bin/env python3
"""FIT-EASYの新店一覧を、本物のブラウザ(Playwright/Chromium)で取得して state/claude_fiteasy.json を更新する。

GitHub Actions(fiteasy-watch.yml)が毎朝1回実行する(失敗した日だけもう1回)。LINEへの報告は daily_report.py が1日1回行う。
取れない/解析できないときは debug/fiteasy/ にHTMLを保存し、state/fiteasy_health.json に記録する。
"""
import datetime
import json
import os
import re
import sys
import time


STATE = "state/claude_fiteasy.json"
HEALTH = "state/fiteasy_health.json"
DEBUG = "debug/fiteasy"
URLS = ["https://shops.fiteasy.jp/new-shops-list-iframe", "https://fiteasy.jp/"]
PREFS = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 "
         "岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split()
OPEN_RE = re.compile(r"((?:\d{1,2}/\d{1,2}|\d{1,2}月\d{1,2}日|今冬|今春|今夏|今秋|近日)\s*(?:\([^)]*\)|（[^）]*）)?\s*OPEN)", re.I)
SHOP_RE = re.compile(r"shop(\d+)")


def jst_today():
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)).strftime("%Y-%m-%d")


def parse(items):
    """items: [{href, text}] -> {shopN: {name,pref,open}}。ページ構造に依存しすぎない緩い解析。"""
    out = {}
    for it in items:
        m = SHOP_RE.search(it["href"])
        if not m:
            continue
        text = re.sub(r"\s+", " ", it["text"]).strip()
        o = OPEN_RE.search(text)
        pref = next((p for p in PREFS if p in text), "")
        nm = re.search(r"([^\s/]+?店)", text.replace(pref, "").replace("FIT-EASY", ""))
        if o and nm:
            out["shop" + m.group(1)] = {"name": nm.group(1), "pref": pref, "open": re.sub(r"\s+", " ", o.group(1)).upper().replace("OPEN", "OPEN").strip()}
    return out


def fetch_items(page, url):
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(2000)
    # 1店舗だけを含む一番大きい祖先要素を、その店の「カード」とみなす(隣の店の文字が混ざらないように)
    items = page.evaluate("""() => {
        const num = a => (a.getAttribute('href').match(/shop(\\d+)/) || [])[1];
        const ids = el => new Set([...el.querySelectorAll('a[href*="shop"]')].map(num).filter(Boolean));
        return [...document.querySelectorAll('a[href*="shop"]')].filter(num).map(a => {
            let el = a;
            while (el.parentElement && el.parentElement !== document.body && ids(el.parentElement).size === 1) el = el.parentElement;
            return {href: a.href, text: el.innerText, html: el.outerHTML.slice(0, 600)};
        });
    }""")
    return items, page.content()


def save_debug(page, html, tag):
    os.makedirs(DEBUG, exist_ok=True)
    with open(f"{DEBUG}/last.html", "w") as f:
        f.write(html[:400000])
    with open(f"{DEBUG}/last.txt", "w") as f:
        f.write(tag)
    try:
        page.screenshot(path=f"{DEBUG}/last.png", full_page=True)
    except Exception:
        pass


def save_debug_text(html, tag):
    os.makedirs(DEBUG, exist_ok=True)
    with open(f"{DEBUG}/last.html", "w") as f:
        f.write(html[:400000])
    with open(f"{DEBUG}/last.txt", "w") as f:
        f.write(tag)


FIT24_URL = "https://www.fit24.jp/top.html"
FIT24_STATE = "state/fit24_openings.json"
FIT24_RE = re.compile(r"(20\d\d(?:/\d{1,2}/\d{1,2}(?:\([^)]\))?|年[春夏秋冬]))\s*(RN)?オープン\s*\n\s*フィットネスジム\s*\n\s*(\S+?[都道府県])\s*\n\s*(\S+店)")


def parse_fit24(text):
    """公式トップの新店情報(日付/業態/都道府県/店名)を読む。"""
    out = {}
    for when, rn, pref, name in FIT24_RE.findall(text):
        kind = "リニューアル" if rn else "開店"
        key = f"FiT24|{name}" + ("|リニューアル" if rn else "")
        out[key] = {"chain": "FiT24", "name": name, "pref": pref, "kind": kind,
                    "open": f"{when} {'リニューアル' if rn else 'OPEN'}", "url": FIT24_URL}
    return out


def watch_fit24():
    """成功ならNone、失敗なら理由を返す。"""
    from playwright.sync_api import sync_playwright
    error = ""
    for n in range(3):
        try:
            with sync_playwright() as p:
                br = p.chromium.launch()
                page = br.new_page(locale="ja-JP")
                page.goto(FIT24_URL, wait_until="networkidle", timeout=60000)
                text, html = page.inner_text("body"), page.content()
                br.close()
            found = parse_fit24(text)
            if not found:
                save_debug_text(html, "FiT24: parse 0")
                error = "解析0件"
                continue
            if os.environ.get("DRY_RUN") == "true":
                print("FIT24 " + json.dumps(list(found.values()), ensure_ascii=False))
            else:
                state = json.load(open(FIT24_STATE)) if os.path.exists(FIT24_STATE) else {"shops": {}}
                state["shops"].update(found)
                json.dump(state, open(FIT24_STATE, "w"), ensure_ascii=False, indent=1)
            print(f"FiT24 取得{len(found)}件")
            return None
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:150]}"
            time.sleep(5 * (n + 1))
    return error


def main():
    """FIT-EASYとFiT24の両方を確認する。片方の失敗で他方を止めない。"""
    try:
        code = watch_fiteasy()
    except Exception as e:
        print("FIT-EASY失敗:", e)
        code = 1
    error = watch_fit24()
    if os.environ.get("DRY_RUN") != "true":
        health = json.load(open(HEALTH)) if os.path.exists(HEALTH) else {"fail_count": 0}
        health["fit24_error"] = error or ""
        if error and not health.get("fail_count"):
            health["fail_count"] = 1
            health["last_error"] = "FiT24: " + error
        json.dump(health, open(HEALTH, "w"), ensure_ascii=False, indent=1)
    return 1 if (code or error) else 0


def watch_fiteasy():
    from playwright.sync_api import sync_playwright
    shops, errors, html = {}, [], ""
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(locale="ja-JP", user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")
        page = ctx.new_page()
        for url in URLS:
            for n in range(3):
                try:
                    items, html = fetch_items(page, url)
                    shops = parse(items)
                    if os.environ.get("DRY_RUN") == "true":
                        for it in items[:4]:
                            print("CARD " + json.dumps(it, ensure_ascii=False))
                    if shops:
                        break
                    errors.append(f"{url} 解析0件(リンク{len(items)}個)")
                    save_debug(page, html, f"{url}: parse 0 / links {len(items)}")
                except Exception as e:
                    errors.append(f"{url} {type(e).__name__}: {str(e)[:150]}")
                time.sleep(5 * (n + 1))
            if shops:
                break
        br.close()
    health = json.load(open(HEALTH)) if os.path.exists(HEALTH) else {"fail_count": 0}
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")
    if not shops:
        health["fail_count"] = health.get("fail_count", 0) + 1
        health["last_error"] = " | ".join(errors)[-600:]
        health["last_fail"] = today
        json.dump(health, open(HEALTH, "w"), ensure_ascii=False, indent=1)
        print("取得失敗:", errors)
        return 1
    state = json.load(open(STATE))
    old = state.get("shops", {})
    # 安全装置: 同じ店名が3件以上、または既知店舗の日程変更が5件超なら解析の誤りとみなし、送らず保存もしない
    names = [v["name"] for v in shops.values()]
    changed = [k for k, v in shops.items() if k in old and old[k].get("open") != v["open"]]
    suspicious = any(names.count(n) >= 3 for n in set(names)) or len(changed) > 5
    if suspicious and os.environ.get("DRY_RUN") != "true":
        save_debug_text(html, f"suspicious: changed={len(changed)}")
        health = json.load(open(HEALTH)) if os.path.exists(HEALTH) else {}
        health.update({"fail_count": health.get("fail_count", 0) + 1, "last_error": "解析結果が不自然なため破棄", "last_fail": today})
        json.dump(health, open(HEALTH, "w"), ensure_ascii=False, indent=1)
        print("解析結果が不自然なため破棄")
        return 1
    lines = []
    for k, v in shops.items():
        url = f"https://shops.fiteasy.jp/{k}"
        if k not in old:
            lines.append(f"■FIT-EASY 新店 {v['name']}({v['pref']}) {v['open']}\n{url}")
        elif old[k].get("open") != v["open"]:
            lines.append(f"■FIT-EASY 日程変更 {v['name']}({v['pref']}) {old[k].get('open')} → {v['open']}\n{url}")
        old[k] = {**old.get(k, {}), **v}
    state["shops"] = old
    if os.environ.get("DRY_RUN") == "true":
        print("RESULT " + json.dumps(shops, ensure_ascii=False))
        for ln in lines:
            print("DIFF " + ln.replace("\n", " "))
        print(f"取得{len(shops)}件 / 差分{len(lines)}件(dry run)")
        return 0
    json.dump(state, open(STATE, "w"), ensure_ascii=False, indent=1)
    health.update({"fail_count": 0, "last_ok": today, "last_ok_jst": jst_today(), "last_error": "", "count": len(shops)})
    json.dump(health, open(HEALTH, "w"), ensure_ascii=False, indent=1)
    print(f"取得{len(shops)}件 / 差分{len(lines)}件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
