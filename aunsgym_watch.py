#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
aunsgym_watch.py

AUN'S GYM（アウンズジム）の全店舗を公式サイトの店舗一覧ページから毎回取得し、
各店舗のGoogleマップの「評価（★）」と「クチコミ件数」を headless browser
(Playwright) で取得して、前回実行時の状態 (state/aunsgym_reviews.json) と
比較する。

LINEへの通知は "変化があったときだけ" 行う:
  - 新規店舗が公式サイトに追加された
  - 既存店舗の評価(★)またはクチコミ件数が前回と変わった

通知が無い（＝変化なし）日はLINEには何も送らない。

LINE送信は gym_watch.py の send_line() をそのまま再利用する
(LINE Messaging API, LINE Notifyではない)。

このスクリプトは標準ライブラリ + Playwright のみに依存する。
Playwrightはheadless Chromiumでgoogle.com/mapsのページを実際に描画して
DOMのテキストから評価/件数を抜き出す。これは無料で完結するが、
Googleマップのページ構造が変わるとセレクタ/正規表現の調整が必要になる
可能性がある点、そして自動アクセスはGoogleの利用規約上グレーゾーンで
ある点に留意すること（個人利用・低頻度(1日1回)の範囲として運用する）。

実行環境:
  - GitHub Actions上で `playwright install --with-deps chromium` 済みであること
  - 環境変数 LINE_CHANNEL_ACCESS_TOKEN / LINE_USER_ID (gym-watchと共通のSecrets)
"""

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from html import unescape
from pathlib import Path

# gym_watch.py と同じディレクトリに置く想定。LINE送信関数を再利用する。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gym_watch import send_line  # noqa: E402

SHOPLIST_URL = "https://kongou.auns-gym.com/shoplist"
STATE_PATH = Path("state/aunsgym_reviews.json")
REPORT_PATH = Path("aunsgym_report.md")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
JST = timezone(timedelta(hours=9))

REGION_NAMES = ["東北", "関東", "中部", "関西", "中国", "四国", "九州", "沖縄"]

STORE_HREF_RE = re.compile(
    r'https://kongou\.auns-gym\.com/([a-z0-9\-]+)/([a-z0-9\-]+)/?'
)

# 店舗一覧ページには wp-content など店舗ではないリンクも含まれうるため、
# 実在する都道府県スラッグに一致するものだけを店舗とみなす。
# (北海道・中国・四国は現状 Coming Soon のため出店ゼロでも問題ない)
KNOWN_PREFECTURE_SLUGS = {
    "hokkaido", "aomori", "iwate", "miyagi", "akita", "yamagata", "fukushima",
    "ibaraki", "tochigi", "gunma", "saitama", "chiba", "tokyo", "kanagawa",
    "niigata", "toyama", "ishikawa", "fukui", "yamanashi", "nagano", "gifu",
    "shizuoka", "aichi", "mie", "shiga", "kyoto", "osaka", "hyogo", "nara",
    "wakayama", "tottori", "shimane", "okayama", "hiroshima", "yamaguchi",
    "tokushima", "kagawa", "ehime", "kochi", "fukuoka", "saga", "nagasaki",
    "kumamoto", "oita", "miyazaki", "kagoshima", "okinawa",
}
MAPS_HREF_RE = re.compile(
    r'href="(https://(?:maps\.app\.goo\.gl|goo\.gl/maps|'
    r'(?:www\.)?google\.com/maps|maps\.google\.com)[^"]+)"'
)
TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
OGTITLE_RE = re.compile(
    r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', re.I
)

# Googleマップのレンダリング済みテキストから "評価(件数)" を拾う。
# 例: "4.3" の直後、近い位置に "(112)" や "112 件のクチコミ" 等が来るパターンに対応。
RATING_COUNT_RE = re.compile(
    r"([0-9]\.[0-9])\s*(?:★|つ星|stars?)?\s*[\(（]\s*([0-9][0-9,]*)\s*[\)）]"
)
RATING_COUNT_RE_ALT = re.compile(
    r"([0-9]\.[0-9])\s*[^\d\n]{0,12}?([0-9][0-9,]{0,6})\s*(?:件|reviews?)"
)


def fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="replace")


def clean_title(raw_title: str) -> str:
    t = unescape(raw_title).strip()
    # "店舗名｜AUN'S GYM(アウンズジム)" のような余分な部分を落とす
    for sep in ["｜", "|", " - ", "：", ":"]:
        if sep in t:
            t = t.split(sep)[0].strip()
    return t


def collect_stores():
    """公式サイトの店舗一覧ページから、現在の全店舗を取得する。
    戻り値: [{"key": "aichi/kanayama", "list_url": "...", "region_hint": "中部"}, ...]
    """
    html = fetch(SHOPLIST_URL)

    # 見出し(東北/関東/...)の出現位置を記録し、各店舗リンクの直前の見出しを地域とする。
    region_positions = []
    for region in REGION_NAMES:
        for m in re.finditer(re.escape(region), html):
            region_positions.append((m.start(), region))
    region_positions.sort()

    def region_for_pos(pos):
        current = "地域不明"
        for p, r in region_positions:
            if p <= pos:
                current = r
            else:
                break
        return current

    seen_keys = set()
    stores = []
    for m in STORE_HREF_RE.finditer(html):
        pref, slug = m.group(1), m.group(2)
        if pref not in KNOWN_PREFECTURE_SLUGS:
            continue
        key = f"{pref}/{slug}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        stores.append(
            {
                "key": key,
                "list_url": f"https://kongou.auns-gym.com/{pref}/{slug}/",
                "region_hint": region_for_pos(m.start()),
            }
        )
    return stores


def extract_store_page_info(store):
    """店舗個別ページから 表示名 と GoogleマップURL を取る。"""
    try:
        html = fetch(store["list_url"])
    except Exception as e:
        return {"name": store["key"], "maps_url": None, "error": f"店舗ページ取得失敗: {e}"}

    name = store["key"]
    og = OGTITLE_RE.search(html)
    if og:
        name = clean_title(og.group(1))
    else:
        t = TITLE_TAG_RE.search(html)
        if t:
            name = clean_title(t.group(1))

    maps_url = None
    mm = MAPS_HREF_RE.search(html)
    if mm:
        maps_url = unescape(mm.group(1))
    else:
        # フォールバック: Googleマップの検索URLを組み立てる
        import urllib.parse as up

        query = f"AUN'S GYM {name}"
        maps_url = "https://www.google.com/maps/search/?api=1&query=" + up.quote(query)

    return {"name": name, "maps_url": maps_url, "error": None}


UI_NOISE_SUBSTRINGS = [
    "クチコミを書く", "道順", "ウェブサイト", "保存", "共有", "電話をかける",
    "概要", "クチコミ", "写真を追加", "写真", "地図を表示", "質問と回答",
    "営業中", "定休日", "営業時間", "と評価しました", "枚の写真", "件の評価",
    "並べ替え", "すべて表示", "関連する検索", "広告", "近くを検索", "ルート",
    "電話番号", "レビューを書く", "ホームページ", "メニュー", "予約する",
]

# Googleマップ上部のタブ名など、完全一致で弾くべきUIラベル
UI_NOISE_EXACT = {
    "アクティビティ", "最新情報", "投稿", "情報", "レビュー", "コミュニティ",
    "商品", "サービス", "店舗", "予約", "注文する", "この施設について",
}


def _looks_like_review_quote(line: str) -> bool:
    line = line.strip()
    if line in UI_NOISE_EXACT:
        return False
    # 実際のクチコミ文として自然な長さ(短すぎるのはタブ名などのUI要素の疑いが強い)
    if not (10 <= len(line) <= 60):
        return False
    if not re.search(r"[ぁ-んァ-ヶ一-龠]", line):
        return False
    if re.fullmatch(r"[\d,.\s★\-()（）件]+", line):
        return False
    for noise in UI_NOISE_SUBSTRINGS:
        if noise in line:
            return False
    return True


def extract_review_quote(text: str):
    """描画済みページのテキストから、短い（概ね15語相当=40字以内）
    クチコミの一文を1つだけ、改変せずそのまま抜き出す。見つからなければNone。
    """
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not _looks_like_review_quote(line):
            continue
        if len(line) <= 40:
            return line
        # 40字を超える場合は、文の区切り(。！？)が40字以内にあればそこで止める
        # (改変ではなく、先頭の一文だけを切り出す)
        cut = re.search(r"^(.{6,40}?[。！？])", line)
        if cut:
            return cut.group(1)
    return None


def scrape_place_info(browser, maps_url: str, retries: int = 1):
    """既に起動済みのbrowser(1つを使い回す)で新しいpageを開き、Googleマップの
    ページから 評価(★)・クチコミ件数・短い引用レビューを抜き出す。
    戻り値: dict(rating, review_count, quote, error)

    注意: Googleマップはページ表示後も裏で通信し続けるため
    "networkidle"(通信が止まるまで待つ)は待ち続けて頻繁にタイムアウトする。
    そのため "domcontentloaded"(HTML構造ができた時点)まで待ってから、
    固定の待ち時間だけ追加する方式にしている。
    """
    last_err = None
    for attempt in range(retries + 1):
        page = browser.new_page(user_agent=USER_AGENT, locale="ja-JP")
        page.set_default_timeout(12000)
        try:
            page.goto(maps_url, wait_until="domcontentloaded", timeout=12000)
            page.wait_for_timeout(2500)
            text = page.inner_text("body")
            m = RATING_COUNT_RE.search(text) or RATING_COUNT_RE_ALT.search(text)
            if m:
                rating = m.group(1)
                count = m.group(2).replace(",", "")
                quote = extract_review_quote(text)
                return {
                    "rating": rating,
                    "review_count": count,
                    "quote": quote,
                    "error": None,
                }
            last_err = "パターンに一致するテキストが見つからず"
        except Exception as e:
            last_err = str(e)
        finally:
            page.close()
    return {"rating": None, "review_count": None, "quote": None, "error": last_err}


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True),
        encoding="utf-8",
    )


def main():
    test_line = "--test-line" in sys.argv
    if test_line:
        ok = send_line("【AUN'S GYM口コミ】テスト通知です。")
        print("送信結果:", ok)
        return

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwrightがインストールされていません。"
              "`pip install playwright && playwright install --with-deps chromium` が必要です。")
        sys.exit(1)

    stores = collect_stores()
    print(f"店舗一覧: {len(stores)}件検出")

    old_state = load_state()
    new_state = {}
    new_store_lines = []
    changed_lines = []
    error_lines = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        for store in stores:
            info = extract_store_page_info(store)
            key = store["key"]

            if info.get("error"):
                error_lines.append(f"- {info.get('name', key)}: {info['error']}")
                # 取得できなかった店舗も「存在はする」として前回値を維持する
                if key in old_state:
                    new_state[key] = old_state[key]
                continue

            name = info["name"]
            maps_url = info["maps_url"]

            result = scrape_place_info(browser, maps_url)
            rating = result["rating"]
            count = result["review_count"]
            quote = result["quote"]
            if rating is None:
                error_lines.append(f"- {name}: 評価/クチコミ件数を情報取得できず（{result['error']}）")

            entry = {
                "name": name,
                "region": store["region_hint"],
                "maps_url": maps_url,
                "rating": rating,
                "review_count": count,
                "quote": quote,
            }
            new_state[key] = entry

            old_entry = old_state.get(key)
            if old_entry is None:
                # 新規店舗: 指定フォーマットで1行にまとめる
                rating_disp = f"★{rating}" if rating else "★情報取得できず"
                count_disp = f"クチコミ{count}件" if count else "クチコミ件数情報取得できず"
                quote_disp = f"「{quote}」" if quote else "(適切な引用なし)"
                new_store_lines.append(
                    f"- [{name}]({maps_url}):{rating_disp}({count_disp}){quote_disp}"
                )
            else:
                old_rating = old_entry.get("rating")
                old_count = old_entry.get("review_count")
                if rating and old_rating and rating != old_rating:
                    changed_lines.append(
                        f"- {name}: 評価 {old_rating} → {rating}（{maps_url}）"
                    )
                if count and old_count and count != old_count:
                    changed_lines.append(
                        f"- {name}: クチコミ件数 {old_count}件 → {count}件（{maps_url}）"
                    )
                old_quote = old_entry.get("quote")
                if quote and quote != old_quote:
                    changed_lines.append(f"- {name}: 新しい引用「{quote}」（{maps_url}）")
        browser.close()

    save_state(new_state)

    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    report_lines = [f"## AUN'S GYM 口コミ監視 ({now} JST)", ""]
    if new_store_lines:
        report_lines.append("### 新規店舗")
        report_lines.extend(new_store_lines)
        report_lines.append("")
    if changed_lines:
        report_lines.append("### 評価・クチコミ件数の変化")
        report_lines.extend(changed_lines)
        report_lines.append("")
    if not new_store_lines and not changed_lines:
        report_lines.append("変化なし。")
        report_lines.append("")
    if error_lines:
        report_lines.append("### 警告")
        report_lines.extend(error_lines)
        report_lines.append("")

    report_text = "\n".join(report_lines)
    REPORT_PATH.write_text(report_text, encoding="utf-8")
    print(report_text)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(report_text + "\n")

    # LINE通知: 新規店舗 or 変化があったときだけ
    if new_store_lines or changed_lines:
        msg_lines = ["【AUN'S GYM口コミ】"]
        if new_store_lines:
            msg_lines.append("■新規店舗")
            msg_lines.extend(new_store_lines)
        if changed_lines:
            msg_lines.append("■評価・件数の変化")
            msg_lines.extend(changed_lines)
        send_line("\n".join(msg_lines))
    else:
        print("変化なしのためLINE通知はスキップ。")


if __name__ == "__main__":
    main()
