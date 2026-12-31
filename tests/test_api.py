"""api.py の HTTP エンドポイントのテスト（TestClient 使用、実ネットワーク不使用）。

STARTS_TOKEN を未設定にすることで認証 middleware は素通りする（expected が空文字のため）。
api.py は各エンドポイント内で StartsDB() を引数なしで生成するため、
テストでは api.StartsDB を一時ファイル DB を使うファクトリに差し替えて本番 DB を汚さない。
"""

import pytest
from fastapi.testclient import TestClient

import api
from db.db import StartsDB


@pytest.fixture
def app_client(tmp_path, monkeypatch):
  monkeypatch.delenv("STARTS_TOKEN", raising=False)
  db_path = str(tmp_path / "api.db")
  monkeypatch.setattr(api, "StartsDB", lambda: StartsDB(db_path=db_path))
  return TestClient(api.app)


def test_post_bookmark_invalid_url_returns_400(app_client, monkeypatch):
  # ドメインが取れない無効 URL → 400。fetch_page_metadata は呼ばれない想定だが念のためモック。
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "should-not-be-used", "image_url": None})
  resp = app_client.post("/api/bookmarks", json={"url": "not a url"})
  assert resp.status_code == 400


def test_post_bookmark_valid_url_succeeds(app_client, monkeypatch):
  monkeypatch.setattr(
    api, "fetch_page_metadata",
    lambda url: {"title": "モックタイトル", "image_url": "https://example.com/og.png"}
  )
  resp = app_client.post("/api/bookmarks", json={"url": "https://example.com/article"})
  assert resp.status_code == 201
  body = resp.json()
  assert body["id"] == StartsDB._hash("https://example.com/article")
  assert body["link"] == "https://example.com/article"
  assert body["title"] == "モックタイトル"
  assert body["domain"] == "example.com"
  assert body["image_url"] == "https://example.com/og.png"
  assert body["memo"] is None
  # ブックマーク一覧に追加されている
  bookmarks = app_client.get("/api/bookmarks").json()
  assert any(b["link"] == "https://example.com/article" for b in bookmarks)


def test_patch_bookmark_updates_title_and_memo(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "旧タイトル", "image_url": None})
  created = app_client.post("/api/bookmarks", json={"url": "https://example.com/article"}).json()
  bookmark_id = created["id"]

  resp = app_client.patch(
    f"/api/bookmarks/{bookmark_id}", json={"title": "新タイトル", "memo": "覚え書き"}
  )
  assert resp.status_code == 200

  bookmarks = app_client.get("/api/bookmarks").json()
  assert bookmarks[0]["title"] == "新タイトル"
  assert bookmarks[0]["memo"] == "覚え書き"


def test_patch_bookmark_blank_title_returns_400(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "旧タイトル", "image_url": None})
  created = app_client.post("/api/bookmarks", json={"url": "https://example.com/article"}).json()
  resp = app_client.patch(f"/api/bookmarks/{created['id']}", json={"title": "   "})
  assert resp.status_code == 400


def test_patch_bookmark_missing_returns_404(app_client):
  resp = app_client.patch("/api/bookmarks/notexist", json={"title": "新タイトル"})
  assert resp.status_code == 404


def test_delete_bookmark_is_physical(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "タイトル", "image_url": None})
  created = app_client.post("/api/bookmarks", json={"url": "https://example.com/article"}).json()
  bookmark_id = created["id"]

  resp = app_client.delete(f"/api/bookmarks/{bookmark_id}")
  assert resp.status_code == 200
  assert resp.json() == {"deleted": bookmark_id}
  assert app_client.get("/api/bookmarks").json() == []

  # 物理削除なので再度削除すると 404
  assert app_client.delete(f"/api/bookmarks/{bookmark_id}").status_code == 404


def test_delete_bookmark_missing_returns_404(app_client):
  resp = app_client.delete("/api/bookmarks/notexist")
  assert resp.status_code == 404


# --- PATCH /api/sources（フィード名変更） ---

def _seed_source(db_path):
  """テスト用に source と feeds を1件ずつ登録する。"""
  db = StartsDB(db_path=db_path)
  db.add_source("https://example.com/feed", "example.com", "旧名")
  db.register_feed("記事", "https://example.com/a", "example.com", "旧名")
  db.conn.close()


def test_patch_source_renames(app_client, tmp_path):
  db_path = str(tmp_path / "api.db")
  _seed_source(db_path)
  resp = app_client.patch(
    "/api/sources", json={"url": "https://example.com/feed", "name": "新名"}
  )
  assert resp.status_code == 200
  assert resp.json()["name"] == "新名"

  # sources 一覧に反映
  sources = app_client.get("/api/sources").json()
  assert any(s["url"] == "https://example.com/feed" and s["name"] == "新名" for s in sources)

  # 既存記事の source_name も更新される
  db = StartsDB(db_path=db_path)
  name = db.conn.execute(
    "SELECT source_name FROM feeds WHERE domain = ?", ("example.com",)
  ).fetchone()[0]
  db.conn.close()
  assert name == "新名"


def test_patch_source_strips_and_rejects_blank(app_client, tmp_path):
  db_path = str(tmp_path / "api.db")
  _seed_source(db_path)
  resp = app_client.patch(
    "/api/sources", json={"url": "https://example.com/feed", "name": "   "}
  )
  assert resp.status_code == 400


def test_patch_source_missing_returns_404(app_client):
  resp = app_client.patch(
    "/api/sources", json={"url": "https://notexist.com/feed", "name": "新名"}
  )
  assert resp.status_code == 404


# --- POST /api/entries/read-all（新着の一括既読化） ---

def test_read_all_marks_entries_and_keeps_bookmarks(app_client, tmp_path):
  db = StartsDB(db_path=str(tmp_path / "api.db"))
  db.register_feed("a", "https://example.com/a", "example.com", "ソース")
  db.register_feed("b", "https://example.com/b", "example.com", "ソース")
  db.register_feed("既読", "https://example.com/c", "example.com", "ソース")
  db.delete_entry(StartsDB._hash("https://example.com/c"))
  db.add_bookmark("保存", "https://example.com/d", "example.com")
  db.conn.close()

  resp = app_client.post("/api/entries/read-all")
  assert resp.status_code == 200
  assert resp.json() == {"updated": 2}

  assert app_client.get("/api/entries").json() == []
  bookmarks = app_client.get("/api/bookmarks").json()
  assert [b["link"] for b in bookmarks] == ["https://example.com/d"]


def test_read_all_no_targets_returns_zero(app_client):
  resp = app_client.post("/api/entries/read-all")
  assert resp.status_code == 200
  assert resp.json() == {"updated": 0}


def test_entry_routes_still_work_after_read_all_added(app_client, tmp_path, monkeypatch):
  monkeypatch.setattr(
    api, "fetch_page_metadata",
    lambda url: {"title": "ページタイトル", "image_url": "https://example.com/og.png"}
  )
  db = StartsDB(db_path=str(tmp_path / "api.db"))
  db.register_feed("既読にする", "https://example.com/a", "example.com", "ソース")
  db.register_feed("保存する", "https://example.com/b", "example.com", "ソース")
  db.conn.close()
  read_id = StartsDB._hash("https://example.com/a")
  save_id = StartsDB._hash("https://example.com/b")

  resp = app_client.delete(f"/api/entries/{read_id}")
  assert resp.status_code == 200
  assert resp.json() == {"deleted": read_id}

  resp = app_client.post(f"/api/entries/{save_id}/save")
  assert resp.status_code == 200
  body = resp.json()
  assert body["id"] == save_id
  assert body["title"] == "ページタイトル"
  assert body["image_url"] == "https://example.com/og.png"

  # 新着一覧から消え、ブックマークに移る
  assert app_client.get("/api/entries").json() == []
  bookmarks = app_client.get("/api/bookmarks").json()
  assert [b["id"] for b in bookmarks] == [save_id]
  assert bookmarks[0]["link"] == "https://example.com/b"


def test_entry_save_uses_feed_title_when_metadata_unavailable(app_client, tmp_path, monkeypatch):
  """ページタイトル取得失敗時（フォールバックが URL）はフィードの title を使う。"""
  link = "https://example.com/b"
  monkeypatch.setattr(
    api, "fetch_page_metadata",
    lambda url: {"title": link, "image_url": None}
  )
  db = StartsDB(db_path=str(tmp_path / "api.db"))
  db.register_feed("フィードのタイトル", link, "example.com", "ソース")
  db.conn.close()
  save_id = StartsDB._hash(link)

  resp = app_client.post(f"/api/entries/{save_id}/save")
  assert resp.status_code == 200
  assert resp.json()["title"] == "フィードのタイトル"


def test_entry_save_missing_returns_404(app_client):
  resp = app_client.post("/api/entries/notexist/save")
  assert resp.status_code == 404


def test_read_all_requires_token(app_client, tmp_path, monkeypatch):
  db = StartsDB(db_path=str(tmp_path / "api.db"))
  db.register_feed("a", "https://example.com/a", "example.com", "ソース")
  db.conn.close()
  monkeypatch.setenv("STARTS_TOKEN", "test-token")

  resp = app_client.post("/api/entries/read-all")
  assert resp.status_code == 403
  # 拒否されたリクエストでは既読化されない
  assert len(app_client.get("/api/entries?token=test-token").json()) == 1
