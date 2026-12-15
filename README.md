# FCチケット受付一覧

Hello! Project オフィシャルファンクラブの X（@ufi_fc）で告知される **チケット受付のお知らせ** だけを集めて、
受付期間・申込締切・公演日・開場/開演・会場・料金を 1 ページで見られるようにするツールです。

@ufi_fc の投稿はすべて FC 公式サイト（upfc.jp）のお知らせ記事へのリンクなので、X ではなく
**その元記事（お知らせ一覧の「コンサート」「イベント」タブ）を直接読み取ります**。X API（有料）は使いません。

## 仕組み

```
GitHub Actions（毎時15分・日本時間 6時〜24時）
  └ scraper/scrape.py が upfc.jp のお知らせ一覧 → 受付記事の本文を読む
      └ docs/data.json を更新してコミット
GitHub Pages
  └ docs/index.html が data.json を読んで一覧表示（スマホ可）
```

| 抽出する記事 | 例 |
| --- | --- |
| FC先行 / 先々行 | 『モーニング娘。'26 コンサートツアー春』FC先行受付のお知らせ |
| NEXT先行 | Hello! Project会員の皆様へ、『○○ Live Tour 2027』FC NEXT先行受付 |
| 2次受付・追加受付 | ○○バースデーイベント FC2次受付のお知らせ |
| 開催決定（＝受付開始） | ★ファンクラブ会員限定イベント★「○○バースデーイベント2027」開催決定！ |
| 当日券・当日券予約 | ○○バースデーイベント 当日券販売のお知らせ |

リセール、払い戻し、配信、グッズの記事は除外します（`scraper/scrape.py` の `INCLUDE` / `EXCLUDE` で調整可能）。

## 画面でできること

- 締切が近い順 / 公演日順 / 掲載順の並べ替え
- 受付状況（受付中・受付前・締切済み）と種別（コンサート / バースデー・FCイベント / 当日券）で絞り込み
- グループ名・メンバー名・会場名で検索
- 締切まで 72 時間以内の受付を赤で表示
- 「申込ページ」「お知らせ記事」「Xの投稿」（@ufi_fc 内の検索結果）へのリンク
- 締切を Google カレンダーに登録するリンク
- 「申込済み」チェック（この端末のブラウザにだけ保存）

## セットアップ（初回のみ・約10分）

1. GitHub で新しいリポジトリを作る（例：`fc-tickets`）。無料プランで Pages を使うには **Public** にします。
2. このフォルダの中身（`.github` フォルダを含む）をすべてアップロードする。
   - ブラウザの場合：リポジトリ画面の「Add file → Upload files」にフォルダごとドラッグ＆ドロップ
3. **Settings → Actions → General → Workflow permissions** を「Read and write permissions」にして Save。
4. **Settings → Pages → Build and deployment** で Source を「Deploy from a branch」、Branch を `main` / `/docs` にして Save。
5. **Actions** タブ →「受付一覧を更新」→「Run workflow」で 1 回手動実行。
6. 数分後に `https://<GitHubユーザー名>.github.io/<リポジトリ名>/` を開く。スマホではホーム画面に追加すると便利です。

## うまく動かないとき（可能性の高い順）

| 症状 | 考えられる原因 | 確認・対処 |
| --- | --- | --- |
| ページが 404 | Pages の設定が未反映 / Branch が `/docs` になっていない | Settings → Pages を再確認。反映に数分かかる |
| データが更新されない | Workflow permissions が Read only | 手順 3 を確認。Actions の実行ログに `403` が出ていないか |
| 定期実行が止まった | Public リポジトリは 60 日間活動がないと定期実行が自動停止 | Actions タブで再有効化（通常は自動コミットで活動扱い） |
| 日程・会場が「記事参照」 | ツアー日程が画像で掲載されている記事 | カードの「日程表（画像）」ボタンで確認 |
| 項目がずれる／空になる | FC サイトの HTML や記事の書式が変わった | Actions のログを確認し `scrape.py` の正規表現を調整 |
| 一覧から記事が漏れる | タイトルが `INCLUDE` に当たらない | `INCLUDE` / `EXCLUDE` にキーワードを追加 |

## 手元で動かす

```bash
pip install -r requirements.txt
python scraper/scrape.py --pages 2      # docs/data.json を更新
python -m http.server -d docs 8000      # http://localhost:8000 で確認
```

## 注意

- 読み込みは 1 リクエストごとに 1.5 秒空け、1 時間に 1 回だけ実行します（相手サイトへの負荷を抑えるため）。間隔は短くしないでください。
- 自動抽出なので、申込前に必ず元のお知らせ記事を確認してください。
- 申込ページはファンクラブへのログインが必要です。

## Discord通知（新しい受付）

毎時の自動更新で、前回のデータになかった受付記事を見つけると Discord に通知します。

1. Discord でサーバーを作成 → 通知用チャンネルの「チャンネルの編集」→「連携サービス」→「ウェブフック」→「新しいウェブフック」→「ウェブフックURLをコピー」
2. GitHub のリポジトリ → Settings → Secrets and variables → Actions → New repository secret
   - Name: `DISCORD_WEBHOOK_URL`
   - Secret: コピーしたURL
3. ページ（アーティファクト／GitHub Pages）上部の「通知設定」→ グループ・種類にチェック →「GitHubで確定」→ 開いた GitHub の画面で「Create」（作成）
   - Actions が Issue の内容を保存して Issue を自動で閉じ、Discord に確認メッセージが届けば設定完了
   - リポジトリの持ち主（自分）が作った Issue だけを処理します
   - 予備：Actions →「通知設定」→「Run workflow」でもグループを指定できます

- 対象の種類：コンサート・バースデー・FCイベント・当日券
- 複数グループの公演は、チェックしたグループが1つでも含まれていれば通知
- 保存後、ページの表示（🔔 Discord通知：…）に反映されるまで数分かかります（それまでは「※変更を反映中」）
- 届かないとき：Actions の「受付一覧を更新」のログで「新しい受付をDiscordに通知」の行を確認（`DISCORD_WEBHOOK_URL が未設定` と出たら手順2を確認）
