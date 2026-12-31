# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 応答言語

- ユーザーへの応答は必ず日本語で行うこと。

## 実行方法

```bash
# 仮想環境のセットアップ
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Web UI 起動 (http://localhost:8000)
uvicorn api:app --reload --host 0.0.0.0

# Dockerで実行
docker compose up -d --build  # Web UI が :8000 で起動
```

## アーキテクチャ

stash は任意のWebページをブックマークとしてSQLiteに保存し、Web UIで管理するブックマーク専用アプリ。RSSリーダー・フィード取得CLI・プッシュ通知機能は削除済み。

**データフロー:**
1. Web UI の追加フォームから `POST /api/bookmarks` に URL を送信
2. `util/url.py` の `get_domain()` でドメインを検証（無効URLは400）
3. `util/feed.py` の `fetch_page_metadata()` でページの `<title>` とOGP画像URLを取得
4. `StartsDB.add_bookmark()` がURLのMD5ハッシュ（`url_2_hash`）をキーに `bookmarks` へUPSERT
5. Web UI が `GET /api/bookmarks` で一覧を取得し、検索・編集（PATCH）・削除（DELETE）を行う

**モジュール構成:**
- `api.py` — FastAPI。ブックマークCRUD API・manifest.json・トークン認証middleware・`static/` の配信
- `db/db.py` — `StartsDB` クラス。SQLite接続・テーブル初期化（旧DB移行含む）・`bookmarks` のCRUD・タグ管理
- `util/feed.py` — `fetch_page_metadata(url)` でページの `<title>` とOGP画像URLを取得、`fetch_page_title(url)` でタイトルのみ取得（ファイル名は旧名のまま）
- `util/url.py` — `get_domain(url)` でURLからドメイン名を抽出
- `static/index.html` — ブックマーク一覧・追加フォーム・検索・編集・削除・テーマ切替のSPA
- `data/` — SQLiteのDBファイル置き場（`stars.db`）、gitignore済み

**DBスキーマ:**
```sql
-- ブックマーク
CREATE TABLE bookmarks (
  url_2_hash TEXT PRIMARY KEY,  -- 記事/URLのMD5ハッシュ
  title      TEXT,
  link       TEXT,
  domain     TEXT,
  memo       TEXT,
  image_url  TEXT,              -- OGP画像URL（取得できなければ NULL）
  created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours')),  -- JST
  updated_at TIMESTAMP
)

-- タグ
CREATE TABLE tags (
  id   INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE
)

-- ブックマークとタグの対応
CREATE TABLE bookmark_tags (
  url_2_hash TEXT NOT NULL,
  tag_id     INTEGER NOT NULL,
  PRIMARY KEY (url_2_hash, tag_id)
)
```

## 実装上の注意（非自明な挙動）

- **ハッシュ生成は1箇所に集約**: ブックマークの一意キー（URLのMD5）生成は `StartsDB._hash` に集約済み。新たにハッシュを計算するときは必ず `StartsDB._hash` を使い、`hashlib.md5(...)` を直書きしないこと。方式変更時に既存キーとの突き合わせがサイレントに壊れるのを防ぐため。
- **削除は物理削除**: `DELETE /api/bookmarks/{id}` は `bookmarks` から**物理削除**する（存在しなければ404）。REST APIはブックマークCRUDのみで、一覧は `GET /api/bookmarks`、追加は `POST /api/bookmarks`、更新は `PATCH /api/bookmarks/{id}`。
- **旧DBからの移行と旧テーブル削除**: `_init_db()` は `bookmarks` を作成した後、`sqlite_master` を確認して旧テーブル `feeds` / `sources` / `push_subscriptions` が存在すれば処理する。`feeds` が存在し `saved` 列があれば `feeds.saved=1` の行を `bookmarks` に `INSERT OR IGNORE`（`url_2_hash, title, link, domain, created_at`）でコピーする（既存ブックマークのmemo等は優先保持）。`saved` 列が無い古いDBでも `PRAGMA table_info(feeds)` で確認するためエラーにならない。その後 `DROP TABLE IF EXISTS` で3つの旧テーブルを削除するため、移行後にブックマークを削除しても再起動で復活しない。新規DBでは旧テーブルが無いので何もしない。
- **ブックマークの UPSERT**: `add_bookmark()` は `url_2_hash` でUPSERTし、既存時は空でない `title` / `domain` / `image_url` のみ更新して既存 `memo` は保持する（既存更新時は `updated_at` も更新）。`update_bookmark()` は `None` でないフィールドのみ更新し `updated_at` を更新する（`memo=""` はクリア）。`POST /api/bookmarks` は `fetch_page_metadata()` でタイトルとOGP画像（`og:image`→`twitter:image`、相対パスは `urljoin`）を取得する。取得失敗時は例外を出さず title はURLフォールバック、image_url は None。APIでは `meta.get("title") or body.url` をタイトルにする。
- **タグ**: `_init_db()` は `CREATE TABLE IF NOT EXISTS` で `tags` / `bookmark_tags` も作成するため、既存DBにも自動追加される（データ影響なし）。タグ名は `_normalize_tag_name()` / `_normalize_tags()` で正規化する（`unicodedata.normalize("NFKC", ...)` で全角英数・記号を半角化 → `\s+` を半角スペース1つに圧縮し前後空白除去 → `.lower()` で小文字統一 → 空文字除外・正規化後の重複除去、順序保持）。`"Web"` / `"web"` / `"ＷＥＢ"` はすべて `"web"` になる。`_init_db()` は `_migrate_tag_names()` で既存タグを正規化・統合し（`INSERT OR IGNORE` で `bookmark_tags` の重複を回避）、空タグと未使用タグを削除する。既に正規化済みなら何もしない。`add_bookmark(..., tags=None)` / `update_bookmark(..., tags=None)` は `tags is None` なら既存タグを変更せず、リスト（`[]` 含む）なら正規化してその内容に置き換える。タグ付き更新/ブックマーク削除のたびに参照されなくなった `tags` 行を掃除する。`fetch_bookmarks()` は `_tags_by_hash()` で一括取得し各要素に `"tags": [...]` を含める（タグ名は `tags.id` の登録順）。`fetch_tags(url_2_hash)` は単一ブックマークのタグ名リストを返す。API は `BookmarkRequest` / `BookmarkUpdateRequest` に `tags: Optional[list[str]] = None` を持ち、`POST` / `PATCH` で受け渡し、`PATCH` のレスポンスにも最新の `tags` を含める。UI はカードに `.bookmark-tags` / `.bookmark-tag` でチップ表示し、編集ダイアログのタグ入力欄ではカンマ `,` と全角カンマ `、` の両方で分割して送信する。編集ダイアログには既存タグ候補チップ（`#editTagCandidates` / `.tag-candidates`）があり、`savedEntries` の全タグから重複を除いて描画する。候補チップはクリックで入力欄のタグを追加／削除（`, ` 区切りに正規化、`.active` / `aria-pressed` で選択状態表示）し、`input` イベントで入力欄の直接編集にも追従する。`data-tag` 等へは `escapeHtml` を適用し、クリックは候補領域へのイベントデリゲーションで処理する。
- **認証**: `STARTS_TOKEN` 設定時、クエリパラメータ `?token=` が一致しないと403。例外パスは `/manifest.json` `/icon.png`（PWA がトークンなしで取得する必要があるため）。`STARTS_TOKEN` 未設定時は認証を行わない（全リクエスト通過）。
- **テーマは手動トグルのみ**: `localStorage` の `s4s-theme` は `"light" | "dark"` の2値で、OS の `prefers-color-scheme` には追従しない。`"dark"` 以外（未保存・無効値・旧仕様の `"auto"`）はすべてライトにフォールバックする。この判定は `static/index.html` の `<head>` にあるインラインスクリプト（FOUC 対策）と末尾 script の `storedTheme()` の**2箇所**にあり、片方だけ変えると画面は正常に見えたまま初期描画とボタン表示がズレる。
- **テーマ色の出どころ**: ダークの色リテラルは `static/index.html` の `--dark-*` に集約されており、配色変更はそこだけ触る（`:root[data-theme="dark"]` は `var()` の張り替えなので色を書き足さない）。ただし**ライトのツールバー色 `#5865f2` だけは3箇所**に存在する — CSS の `--accent`、`<meta name="theme-color">` の `content`、`api.py` の manifest `theme_color`。後ろ2つは CSS を参照できない手書きのフォールバックなので、配色変更時に取り残される。
- **テスト**: `pytest` を導入済み。`pip install -r requirements-dev.txt` 後に `pytest` で実行する（テストは `tests/` 配下）。`StartsDB(db_path=...)` で一時ファイル DB を渡してテスト間を隔離する（引数なしなら従来どおり `data/stars.db`）。API テストは `STARTS_TOKEN` 未設定で認証 middleware を素通りさせ、`api.StartsDB` を一時 DB ファクトリに、`api.fetch_page_metadata` をモックに差し替える。実ネットワークは叩かない（`requests.get` を monkeypatch）。旧DB移行は `sqlite3` で旧スキーマのDBを組み立てて `StartsDB` を開いて検証する。`util/url.py` の `python util/url.py` によるインライン assert も従来どおり残してある。`static/index.html` は pytest の対象外なので、変更時は PR 本文に手動確認の観点を列挙する。
- **コード規約**: Python はインデント2スペース（PEP8 の4スペースではない）。既存ファイルに合わせること。

## 開発ワークフロー（developer / reviewer）

`.claude/agents/` に2つのサブエージェント定義がある。実装作業はこのフローで進める。

- `developer.md` — 実装担当。着手前に**日本語で設計方針を提示して合意**を取り、その後 **GitHub issue を作成**（`gh issue create`）し、**作業ブランチを切って**（`main` では作業しない。`feature/<概要>` または `fix/<概要>`、可能なら issue 番号を含める）実装する。**ブランチは必ず最新の `main` を起点に切る**（例: `git switch -c feature/42-tag-filter main`）。他の feature/fix ブランチの上に重ねて切らない（差分が混ざりレビュー・マージが煩雑になるため）。
- `reviewer.md` — レビュー担当。自分では修正せず、重要度・`file:line`・理由・修正方針を添えて日本語で指摘する。

標準フロー: 設計方針提示 → **合意（唯一の確認ポイント）** → issue 作成 → ブランチ作成 → 実装 → reviewer レビュー（2〜3往復で収束）→ コミット → push → **PR 作成まで自動**。

**自走の原則**: 着手前の設計方針の合意だけ確認を取り、それ以降は途中で操作確認を求めずに最後まで進める（issue 作成・コミット・push・PR 作成も含めて確認不要）。開発ループの途中で逐一ユーザーに確認しないこと。

**push 前の機密情報チェック（必須・省略不可）**: 自走中でも、push する前に機密情報の混入がないかを**必ず**確認する。`git status` / `git diff --cached --name-only` で `.env` `docker-compose.override.yml` `*.db` `*.pem` `*.key` 等が追跡対象に含まれていないか、`git diff --cached` の中身にトークン・API キー・パスワード・`STARTS_TOKEN` の実値がベタ書きされていないか（変数名の言及は可）を確認する。`.venv` / `docker-compose.override.yml` / `data/`（`data/.gitignore`）は `.gitignore` 済み。疑わしければ push を止めてユーザーに確認する。

**気づきの報告**: CLAUDE.md / メモリに残すべき規約・前提・落とし穴に気づいたら、作業を止めずに進め、**完了後にまとめて提案・報告する**（ループの途中で止めない）。

**実装はサブエージェントに委譲**: 実装作業はメインで直接編集せず developer サブエージェントに任せる。サブエージェントの編集が承認プロンプトで止まらないよう、`.claude/settings.local.json` の `permissions.allow` に `Edit(./**)` / `Write(./**)` を許可済み（プロジェクト配下にスコープ。`Edit`/`Write` の bare 許可はリポジトリ外まで書けてしまうためセキュリティ上避ける）。

## サーバへのデプロイ (Docker)

```bash
# アプリを /srv/docker/stash に配置
git clone <repo> /srv/docker/stash
cd /srv/docker/stash

# Dockerコンテナを起動（Web UIが :8000 で起動）
docker compose up -d --build
```

## 環境

- Python 3.14（Docker: `python:3.14.2-slim-trixie`）、ローカル仮想環境は `.venv/`
- SQLiteのDBファイルは `data/stars.db`
- 環境変数:
  - `STARTS_TOKEN` — トークン認証（未設定時は認証なし）
  ```bash
  export STARTS_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
  docker compose up -d --build
  # アクセス: http://localhost:8000/?token=<token>
  ```
- ローカル開発では `docker-compose.override.yml`（gitignore済み）で `STARTS_TOKEN` を上書きできる。秘密情報を含むためコミットしないこと。
