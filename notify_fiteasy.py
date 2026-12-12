#!/usr/bin/env python3
"""state/claude_fiteasy.json の直近コミットでの差分を、LINEに通知する。

Claudeの定期タスクがFIT-EASYの新店リストを取得して state/claude_fiteasy.json をpushすると、
GitHub Actions(notify-fiteasy.yml)がこのスクリプトを実行し、増えた店舗・オープン日の変更をLINEで送る。
"""
import json
import subprocess
import sys

from gym_watch import send_line

PATH = "state/claude_fiteasy.json"


def load(rev):
    try:
        out = subprocess.run(["git", "show", f"{rev}:{PATH}"], capture_output=True, text=True, check=True).stdout
        return json.loads(out).get("shops", {})
    except Exception:
        return None


def main():
    before_rev = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1"
    after_rev = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    before, after = load(before_rev), load(after_rev)
    if before is None or after is None:
        print("比較できる前後のファイルがないため、通知なし")
        return 0
    lines = []
    for k, v in after.items():
        url = f"https://shops.fiteasy.jp/{k}"
        if k not in before:
            lines.append(f"■FIT-EASY 新店 {v['name']}({v['pref']}) {v['open']}\n{url}")
        elif before[k].get("open") != v.get("open"):
            lines.append(f"■FIT-EASY 日程変更 {v['name']}({v['pref']}) {before[k].get('open')} → {v['open']}\n{url}")
    if not lines:
        print("通知する差分なし")
        return 0
    send_line("FIT-EASYの新店情報\n\n" + "\n\n".join(lines))
    print(f"{len(lines)}件をLINEに送信")
    return 0


if __name__ == "__main__":
    sys.exit(main())
