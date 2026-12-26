#!/usr/bin/env python3
"""ジムの開店・閉店・リニューアル情報を、1日1回まとめてLINEに送る。

前回報告した内容(state/reported.json)との差分だけを載せる。差分が無い日は「本日の新規情報はありません」。
--init は、今の内容を報告済みとして記録するだけ(送信しない)。
"""
import datetime
import json
import os
import re
import sys

from gym_watch import send_line

JST = datetime.timezone(datetime.timedelta(hours=9))
SNAP = "state/reported.json"


def read(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def main():
    today = datetime.datetime.now(JST).strftime("%Y-%m-%d")
    init = "--init" in sys.argv
    snap = read(SNAP, {"openings": {}, "fiteasy": {}, "urls": [], "last_sent": ""})
    if not init and snap.get("last_sent") == today:
        print("本日は報告済み")
        return 0
    lines = []

    fe = read("state/claude_fiteasy.json", {}).get("shops", {})
    for k, v in fe.items():
        url, old = f"https://shops.fiteasy.jp/{k}", snap["fiteasy"].get(k)
        if old is None:
            lines.append(f"■新店 FIT-EASY {v['name']}({v['pref']}) {v['open']}\n{url}")
        elif old != v["open"]:
            lines.append(f"■日程変更 FIT-EASY {v['name']}({v['pref']}) {old} → {v['open']}\n{url}")
        snap["fiteasy"][k] = v["open"]

    op = read("state/claude_openings.json", {})
    for k, v in op.get("shops", {}).items():
        old = snap["openings"].get(k)
        snap["openings"][k] = v["open"]
        if op.get("baseline") or old == v["open"]:
            continue
        kind = v.get("kind", "開店")
        label = "新店" if kind == "開店" else kind
        if old is not None:
            label += "・日程変更"
        tag = "[HYROX] " if v.get("hyrox") else ""
        when = v["open"] if old is None else f"{old} → {v['open']}"
        tail = f"\n{v['url']}" if v.get("url") else ""
        lines.append(f"■{label} {tag}{v.get('chain', k.split('|')[0])} {v['name']}({v.get('pref', '')}) {when}{tail}")

    # FiT24公式の新店・リニューアル予定(これから先のものだけ)
    for k, v in read("state/fit24_openings.json", {}).get("shops", {}).items():
        old = snap.setdefault("fit24", {}).get(k)
        snap["fit24"][k] = v["open"]
        d = re.match(r"(\d{4})/(\d+)/(\d+)", v["open"])
        if old == v["open"] or (d and datetime.date(*map(int, d.groups())).isoformat() < today):
            continue
        label = "新店" if v["kind"] == "開店" else v["kind"]
        if old is not None:
            label += "・日程変更"
        when = v["open"] if old is None else f"{old} → {v['open']}"
        lines.append(f"■{label} FiT24 {v['name']}({v['pref']}) {when}\n{v['url']}")

    health = read("state/fiteasy_health.json", {})
    fit24_failing = bool(health.get("fit24_error"))
    failing = health.get("fail_count", 0) > 0 and not str(health.get("last_error", "")).startswith("FiT24")
    # 各チェーンの新規ページ検出(gym_watch.py)。FIT-EASYは一覧が取れている日は重複するので省く
    if os.path.exists("latest_report.md"):
        with open("latest_report.md") as f:
            for ln in f:
                m = re.match(r"(■.+?)\s+(https?://\S+)\s*$", ln)
                if not m or m.group(2) in snap["urls"]:
                    continue
                snap["urls"].append(m.group(2))
                if "FIT-EASY" in m.group(1) and not failing:
                    continue
                lines.append(f"{m.group(1)}\n{m.group(2)}")
    snap["urls"] = snap["urls"][-2000:]

    if not init:
        chunks, cur = [], f"ジム情報 {today} の報告"
        for ln in lines or ["本日の新規情報はありません"]:
            if len(cur) + len(ln) > 4000:
                chunks.append(cur)
                cur = ""
            cur += "\n\n" + ln
        if failing:
            cur += "\n\n※FIT-EASYの一覧は取得に失敗していて未確認です"
        if fit24_failing:
            cur += "\n\n※FiT24の一覧は取得に失敗していて未確認です"
        for c in chunks + [cur]:
            if not send_line(c.strip()):
                return 1
        snap["last_sent"] = today
        print(f"{len(lines)}件を報告")
    with open(SNAP, "w") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
