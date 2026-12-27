#!/usr/bin/env python3
"""ジムの開店・閉店・リニューアル情報を、都道府県別にまとめてLINEに送る(1日1回)。

通常: 前回報告した内容(state/reported.json)からの追加と、日付・季節の変更(変更前 → 変更後)だけを送る。
--all : 今の一覧をすべて送り、それを起点として記録する(手動で一度だけ使う)。
--preview : 送信も保存もせず、文面を表示する。
"""
import datetime
import json
import os
import re
import sys

from gym_watch import send_line

JST = datetime.timezone(datetime.timedelta(hours=9))
SNAP = "state/reported.json"
PREFS = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 "
         "岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split()
OTHER = "その他(都道府県未確認)"
ORDER = {"新店": 0, "閉店": 1, "リニューアル": 2}


def read(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def open_date(text, today):
    """表示の日付を date にする。日まで分からないもの(春・下旬など)は None。"""
    m = re.match(r"(?:(\d{4})/)?(\d{1,2})/(\d{1,2})", text)
    if not m:
        return None
    month, day = int(m.group(2)), int(m.group(3))
    year = int(m.group(1)) if m.group(1) else today.year
    d = datetime.date(year, month, day)
    if not m.group(1) and (today - d).days > 180:
        d = d.replace(year=year + 1)
    return d


def collect():
    """(区分キー, id, 項目) の一覧。項目は chain,name,pref,open,kind,url,hyrox。"""
    for k, v in read("state/claude_fiteasy.json", {}).get("shops", {}).items():
        yield "fiteasy", k, {**v, "chain": "FIT-EASY", "kind": "開店", "url": f"https://shops.fiteasy.jp/{k}"}
    official = read("state/fit24_openings.json", {}).get("shops", {})
    for group, path in (("openings", "state/claude_openings.json"), ("fit24", "state/fit24_openings.json")):
        for k, v in read(path, {}).get("shops", {}).items():
            if group == "openings" and k.replace("JOYFIT24|", "JOYFIT|") in official:
                continue
            yield group, k, {**v, "chain": v.get("chain", k.split("|")[0]), "kind": v.get("kind", "開店")}


def grouped(entries):
    """[(pref, label, text)] を 新店 → 閉店 → リニューアル に分け、それぞれ都道府県順の本文ブロックにする。"""
    blocks = []
    for section in ORDER:
        by = {}
        for pref, label, text in entries:
            if label.split("・")[0] == section:
                key = next((p for p in PREFS if str(pref).startswith(p)), OTHER)
                by.setdefault(key, []).append(text)
        if not by:
            continue
        head = f"━━ {section} {sum(map(len, by.values()))}件 ━━"
        for p in PREFS + [OTHER]:
            if p in by:
                body = f"【{p}】\n" + "\n".join(by[p])
                blocks.append(f"{head}\n\n{body}" if head else body)
                head = ""
    return blocks


def send(title, blocks, notes):
    chunks, cur = [], title
    for b in blocks + notes:
        if len(cur) + len(b) + 2 > 4000:
            chunks.append(cur)
            cur = title + "(続き)"
        cur += "\n\n" + b
    chunks.append(cur)
    if "--preview" in sys.argv:
        print("\n=====\n".join(chunks))
        return True
    return all(send_line(c) for c in chunks)


def main():
    today = datetime.datetime.now(JST).date()
    full, preview = "--all" in sys.argv, "--preview" in sys.argv
    snap = read(SNAP, {})
    for g in ("openings", "fiteasy", "fit24"):
        snap.setdefault(g, {})
    snap.setdefault("urls", [])
    if not (full or preview) and snap.get("last_sent") == today.isoformat():
        print("本日は報告済み")
        return 0

    entries = []
    for group, k, v in collect():
        old = snap[group].get(k)
        snap[group][k] = v["open"]
        d = open_date(v["open"], today)
        past = d is not None and d < today
        label = "新店" if v["kind"] == "開店" else v["kind"]
        tag = "[HYROX]" if v.get("hyrox") else ""
        name = f"{tag}{v['chain']} {v['name']}"
        if full:
            # 起点の一覧: FIT-EASYとFiT24は公式の新店欄にある全件、その他はこれから先の予定だけ
            if past and group == "openings":
                continue
            done = "(実施済)" if past else ""
            entries.append((v.get("pref", ""), label, f"・{label} {name} {v['open']}{done}"))
            continue
        if old == v["open"] or (old is None and past and group != "fiteasy"):
            continue
        url = f"\n{v['url']}" if v.get("url") else ""
        if old is None:
            entries.append((v.get("pref", ""), label, f"・{label} {name} {v['open']}{url}"))
        else:
            entries.append((v.get("pref", ""), label, f"・{label}の日程変更 {name}\n 変更前: {old}\n 変更後: {v['open']}{url}"))

    health = read("state/fiteasy_health.json", {})
    fe_failing = health.get("fail_count", 0) > 0 and not str(health.get("last_error", "")).startswith("FiT24")
    # 各チェーンの新規ページ検出(gym_watch.py)。FIT-EASYは一覧が取れている日は重複するので省く
    if os.path.exists("latest_report.md"):
        with open("latest_report.md") as f:
            for ln in f:
                m = re.match(r"■(.+?)\s+(https?://\S+)\s*$", ln)
                if not m or m.group(2) in snap["urls"]:
                    continue
                snap["urls"].append(m.group(2))
                if full or ("FIT-EASY" in m.group(1) and not fe_failing):
                    continue
                pref = next((p for p in PREFS if p in m.group(1)), "")
                entries.append((pref, "新店", f"・新店ページ {m.group(1)}\n{m.group(2)}"))
    snap["urls"] = snap["urls"][-2000:]

    notes = []
    if fe_failing:
        notes.append("※FIT-EASYの一覧は取得に失敗していて未確認です")
    if health.get("fit24_error"):
        notes.append("※FiT24の一覧は取得に失敗していて未確認です")
    for name in read("state/official_health.json", {}):
        if name != "joyfit_ok":
            notes.append(f"※{name}の公式サイトは取得に失敗していて未確認です")
    if not fe_failing and health.get("last_ok_jst") != today.isoformat():
        notes.append("※FIT-EASY・FiT24・FIT PLACE24・JOYFITの今日の確認がまだ終わっていません")
    watch = read("state/watch_health.json", {})
    if watch.get("date") != today.isoformat():
        notes.append("※各チェーンの店舗ページの今日の確認がまだ終わっていません")
    elif watch.get("unread"):
        notes.append("※読めなかったため未確認: " + "、".join(watch["unread"]))
    day = today.strftime("%-m/%-d")
    title = f"ジム情報 現在の一覧 {day}({len(entries)}件)" if full else f"ジム情報 {day}の報告({len(entries)}件)"
    blocks = grouped(entries) or ["本日の新規情報はありません"]
    if not send(title, blocks, notes):
        return 1
    print(f"{len(entries)}件")
    if not preview:
        if not full:
            snap["last_sent"] = today.isoformat()
        with open(SNAP, "w") as f:
            json.dump(snap, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
