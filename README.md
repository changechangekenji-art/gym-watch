# gym-watch

ジムチェーンの新規出店を公式サイトから検出します。GitHub Actionsで毎日 06:17 JST に実行します。

- エニタイムフィットネス: sitemap内の店舗ページ(1階層スラッグ)の増加を検出
- chocoZAP: sitemapの `/info/N` のうち、タイトルに「オープン」を含むお知らせを検出
- 初回実行は基準線を保存するだけで、報告しません
- 結果は Actions のジョブサマリーと `latest_report.md` に出ます
- チェーン追加は `gym_watch.py` の `CHAINS` に1件足します

手動実行: Actions タブ → gym-watch → Run workflow
