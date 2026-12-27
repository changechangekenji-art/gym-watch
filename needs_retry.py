#!/usr/bin/env python3
"""朝の予備実行が必要かを判定する。今日(JST)の確認がすべて成功していれば no、そうでなければ yes を表示する。"""
import datetime
import json
import os

JST = datetime.timezone(datetime.timedelta(hours=9))


def read(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def needs_retry(today):
    fiteasy, official = read("state/fiteasy_health.json"), read("state/official_health.json")
    ok = (fiteasy.get("last_ok_jst") == today and not fiteasy.get("fail_count") and not fiteasy.get("fit24_error")
          and official.get("joyfit_ok") == today and set(official) == {"joyfit_ok"})
    return not ok


if __name__ == "__main__":
    print("yes" if needs_retry(datetime.datetime.now(JST).date().isoformat()) else "no")
