# stash

stash は任意のWebページをブックマークとして保存・管理する自分専用のブックマーク管理アプリです。追加時にページのタイトルとOGPサムネイル画像を取得し、メモ・検索・編集・削除ができます。

## 技術スタック

- Python 3.14
- SQLite
- FastAPI / uvicorn
- BeautifulSoup4 / requests（ページのタイトル・OGP画像取得）

## セットアップ

### Docker（推奨）

```bash
docker compose up -d --build
```

Web UI: http://localhost:8000

### ローカル

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn api:app --reload --host 0.0.0.0
```

## 認証

`STARTS_TOKEN` を設定すると、クエリパラメータ `?token=` が一致するリクエストのみ許可されます（不一致は403）。`STARTS_TOKEN` 未設定時は認証を行いません。

`docker-compose.override.yml` をプロジェクトルートに作成します（gitignore済み）：

```yaml
services:
  app:
    environment:
      - STARTS_TOKEN=<your-token>
```

トークンの生成：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

`docker compose up` 時に自動で読み込まれます。

アクセスURL：
```
https://example.com/stash/?token=<token>
```

このURLをスマホにブックマークしてください。トークンなしのアクセスは403になります。

## Web UI

`http://localhost:8000` にアクセスすると以下が利用できます。

- **ブックマーク追加** — URLを入力して追加。ページの `<title>` とOGP画像（`og:image`、なければ `twitter:image`）を取得して保存する。取得に失敗した場合はタイトルにURLを保存する
- **ブックマーク一覧** — サムネイル、タイトルリンク、ドメイン、登録日時、メモをカード表示する
- **検索** — タイトル・メモで絞り込む
- **編集** — タイトルとメモを変更する
- **削除** — ブックマークを物理削除する
- **テーマ切替** — ヘッダーのボタンでライト／ダークを手動切替（OS設定には追従しない）
- **PWA** — `manifest.json` によりホーム画面に追加できる

ヘッダーの `stash` をクリックすると一覧を再取得します。

## DB

`data/stars.db` の `bookmarks` テーブルに保存します。

```sql
CREATE TABLE bookmarks (
  url_2_hash TEXT PRIMARY KEY,  -- 記事/URLのMD5ハッシュ
  title      TEXT,
  link       TEXT,
  domain     TEXT,
  memo       TEXT,
  image_url  TEXT,              -- OGP画像URL（取得できなければ NULL）
  created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours')),
  updated_at TIMESTAMP
)
```

旧RSSリーダー版のDB（`feeds` / `sources` / `push_subscriptions`）が存在する場合、起動時に旧 `feeds.saved=1` のレコードを `bookmarks` へ自動移行し、旧テーブルを削除します。削除済みのブックマークが再起動で復活することはありません。

```bash
docker compose exec app sqlite3 data/stars.db
sqlite> .headers on
sqlite> .mode column
sqlite> SELECT * FROM bookmarks;  -- ブックマーク一覧
sqlite> .quit
```
