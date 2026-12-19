#!/usr/bin/env python3
"""state/claude_openings.json の直近コミットでの差分を、LINEに通知する。

Claudeの定期タスク(24時間ジム競合チェック)が、FIT-EASY以外のチェーンの
「オープン予定店舗(オープン日つき)」を state/claude_openings.json に保存してpushすると、
GitHub Actions(notify-openings.yml)がこのスクリプトを実行し、新店・オープン日の変更をLINEで送る。
shops のキーは「チェーン名|店名」。"baseline": true のときは初回の基準線保存なので通知しない。
"""
import json
import subprocess
import sys

from gym_watch import send_line

PATH = "state/claude_openings.json"


def load(rev):
    try:
        out = subprocess.run(["git", "show", f"{rev}:{PATH}"], capture_output=True, text=True, check=True).stdout
        return json.loads(out)
    except Exception:
        return None


def main():
    before_rev = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1"
    after_rev = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    before, after = load(before_rev), load(after_rev)
    if before is None or after is None:
        print("比較できる前後のファイルがないため、通知なし")
        return 0
    if after.get("baseline"):
        print("基準線の保存のため、通知なし")
        return 0
    b, a = before.get("shops", {}), after.get("shops", {})
    lines = []
    for k, v in a.items():
        tail = f"\n{v['url']}" if v.get("url") else ""
        head = f"{v.get('chain', k.split('|')[0])} {v['name']}({v.get('pref', '')})"
        if k not in b:
            lines.append(f"■新店 {head} {v['open']}{tail}")
        elif b[k].get("open") != v.get("open"):
            lines.append(f"■日程変更 {head} {b[k].get('open')} → {v['open']}{tail}")
    if not lines:
        print("通知する差分なし")
        return 0
    send_line("24時間ジムの新店・日程変更\n\n" + "\n\n".join(lines))
    print(f"{len(lines)}件をLINEに送信")
    return 0


if __name__ == "__main__":
    sys.exit(main())
