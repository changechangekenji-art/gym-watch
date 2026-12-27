# gym-watch

24時間ジムの新規出店を公式サイトから検出し、LINEに通知します。GitHub Actionsで毎朝実行します。

## 監視対象
エニタイムフィットネス / chocoZAP / ECOFIT24 / ワールドプラスジム / FIT PLACE24 / LifeFit / FIT-EASY / URBAN FIT24 / FiT24

- 初回実行はチェーンごとに基準線を保存するだけで、通知しません
- 結果は Actions のジョブサマリーと `latest_report.md` に出ます
- チェーン追加は `gym_watch.py` の `CHAINS` に1件足します

## LINE通知の設定(約10分)
LINE Notify は2025年3月で終了したため、Messaging API を使います(無料枠で十分)。

1. [LINE Developers](https://developers.line.biz/) でプロバイダーを作り、「Messaging API」チャネルを新規作成
2. チャネル基本設定の末尾にある「あなたのユーザーID」(`U` で始まる文字列)を控える
3. 「Messaging API設定」で「チャネルアクセストークン(長期)」を発行して控える
4. 同じ画面のQRコードで、作ったボットを自分のLINEで友だち追加
5. このリポジトリの Settings → Secrets and variables → Actions に登録
   - `LINE_CHANNEL_ACCESS_TOKEN` : 手順3のトークン
   - `LINE_USER_ID` : 手順2のユーザーID
6. Actions → gym-watch → Run workflow で手動実行

## 初回確認
手動実行後、ジョブサマリーの「警告」に「店舗URLが0件」が出たチェーンは、URLパターンの見直しが必要です。

## 全体構成(引き継ぎメモ)
- **A. gym-watch.yml**: `gym_watch.py` を毎日実行し、新店があればLINE送信。状態は `state/seen.json`。
- **B. FIT-EASY専用**: GitHub ActionsからはFIT-EASYのサイトが403のため、Claudeの定期タスク(毎朝6:47)が `https://shops.fiteasy.jp/new-shops-list-iframe` を読み、差分を `state/claude_fiteasy.json` としてpush → `notify-fiteasy.yml` がLINE通知。
- **B2. 他チェーンのオープン予定**: Claudeの定期タスクが `state/claude_openings.json`(キーは「チェーン名|店名」)をpush → `notify-openings.yml` がLINE通知。`baseline: true` の間は通知しない。
- **別件**: `aunsgym_*` と `aunsgym-watch.yml` はAUN'S GYMの口コミ監視。`send_line` を再利用している。本件とは別なので触らない。

## 運用メモ
- LINEは1日1回(07:47 JST予定)`daily_report.py` がまとめて送る。新店がない日も届く。読めなかったチェーンは「※」で書く。
- `fiteasy-watch.yml` は06:05の1回。失敗した日だけ07:05の予備実行(`needs_retry.py` が判定)。
- 消えたお知らせ(404)は7日続いたら読むのをやめる(`state/watch_health.json`)。
- Actionsが状態をコミットするため、pushが拒否されたら `git pull --rebase origin main` してから再push。
- Secretsは `LINE_CHANNEL_ACCESS_TOKEN` と `LINE_USER_ID`(値はここに書かない)。
- 重複通知に注意: 同じ新店を複数の定期タスクが報告すると、LINEが2通届く。
- Googleマップへの保存は、Claude in Chrome経由で非公開リスト「新店チェック」に住所ピンとして追加する試験運用(未登録店は店舗ではなく住所で保存される)。
