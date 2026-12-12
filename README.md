# gym-watch

24時間ジムの新規出店を公式サイトから検出し、LINEに通知します。GitHub Actionsで毎日 06:17 JST に実行します。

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
