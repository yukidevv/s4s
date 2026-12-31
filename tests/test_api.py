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
  assert body["tags"] == []
  # ブックマーク一覧に追加されている
  bookmarks = app_client.get("/api/bookmarks").json()
  assert any(b["link"] == "https://example.com/article" for b in bookmarks)


def test_post_bookmark_title_falls_back_to_url(app_client, monkeypatch):
  """タイトルが取得できない場合（空）は URL をタイトルにする。"""
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "", "image_url": None})
  resp = app_client.post("/api/bookmarks", json={"url": "https://example.com/article"})
  assert resp.status_code == 201
  assert resp.json()["title"] == "https://example.com/article"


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


# --- manifest ---

def test_manifest_defaults(app_client):
  resp = app_client.get("/manifest.json")
  assert resp.status_code == 200
  body = resp.json()
  assert body["name"] == "stash"
  assert body["short_name"] == "stash"
  assert "ブックマーク" in body["description"]
  assert body["start_url"] == "/"
  assert body["theme_color"] == "#5865f2"


def test_manifest_with_token_and_base(app_client):
  resp = app_client.get("/manifest.json?token=abc&base=/stash")
  assert resp.status_code == 200
  assert resp.json()["start_url"] == "/stash/?token=abc"


# --- 認証 ---

def test_auth_blocks_bookmarks_without_token(app_client, monkeypatch):
  monkeypatch.setenv("STARTS_TOKEN", "test-token")
  assert app_client.get("/api/bookmarks").status_code == 403
  assert app_client.get("/api/bookmarks?token=test-token").status_code == 200


def test_auth_allows_manifest_and_icon_without_token(app_client, monkeypatch):
  monkeypatch.setenv("STARTS_TOKEN", "test-token")
  assert app_client.get("/manifest.json").status_code == 200
  assert app_client.get("/icon.png").status_code == 200


# --- 削除したRSS・プッシュ機能のルートが存在しないこと ---

def test_removed_rss_and_push_routes_are_gone(app_client):
  assert app_client.get("/api/entries").status_code == 404
  assert app_client.get("/api/sources").status_code == 404
  assert app_client.get("/api/vapid-public-key").status_code == 404
  assert app_client.get("/sw.js").status_code == 404


# --- タグ ---

def test_post_bookmark_with_tags(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "タグ付き", "image_url": None})
  resp = app_client.post(
    "/api/bookmarks",
    json={"url": "https://example.com/tagged", "tags": [" 仕事 ", "python", "仕事", ""]}
  )
  assert resp.status_code == 201
  body = resp.json()
  assert body["tags"] == ["仕事", "python"]

  bookmarks = app_client.get("/api/bookmarks").json()
  assert len(bookmarks) == 1
  assert bookmarks[0]["tags"] == ["仕事", "python"]


def test_patch_bookmark_updates_and_clears_tags(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "タグ付き", "image_url": None})
  created = app_client.post(
    "/api/bookmarks",
    json={"url": "https://example.com/tagged", "tags": ["old"]}
  ).json()
  bookmark_id = created["id"]

  resp = app_client.patch(
    f"/api/bookmarks/{bookmark_id}",
    json={"title": "新タイトル", "memo": "メモ", "tags": ["new1", " new2 "]}
  )
  assert resp.status_code == 200
  assert resp.json()["tags"] == ["new1", "new2"]
  bookmarks = app_client.get("/api/bookmarks").json()
  assert bookmarks[0]["tags"] == ["new1", "new2"]

  # tags を送らない PATCH は既存タグを維持し、レスポンスにも現在のタグが入る
  resp = app_client.patch(f"/api/bookmarks/{bookmark_id}", json={"memo": "更新メモ"})
  assert resp.status_code == 200
  assert resp.json()["tags"] == ["new1", "new2"]
  assert app_client.get("/api/bookmarks").json()[0]["tags"] == ["new1", "new2"]

  # 空リストでタグを全削除
  resp = app_client.patch(f"/api/bookmarks/{bookmark_id}", json={"tags": []})
  assert resp.status_code == 200
  assert resp.json()["tags"] == []
  assert app_client.get("/api/bookmarks").json()[0]["tags"] == []


def test_post_and_patch_tags_normalized_case_and_width(app_client, monkeypatch):
  monkeypatch.setattr(api, "fetch_page_metadata", lambda url: {"title": "タグ正規化", "image_url": None})
  resp = app_client.post(
    "/api/bookmarks",
    json={"url": "https://example.com/norm", "tags": ["Web", "ＷＥＢ", "ＡＩ"]},
  )
  assert resp.status_code == 201
  body = resp.json()
  assert body["tags"] == ["web", "ai"]

  # PATCH でも同じ正規化が効き、大文字・全角表記が同じ "web" タグにまとまる
  resp = app_client.patch(
    f"/api/bookmarks/{body['id']}",
    json={"tags": [" WEB ", "web", "Ｃ＋＋"]},
  )
  assert resp.status_code == 200
  assert resp.json()["tags"] == ["web", "c++"]

  # 別ブックマークから同じ表記揺れタグを付けても同一タグとして扱われる
  created2 = app_client.post(
    "/api/bookmarks",
    json={"url": "https://example.com/norm2", "tags": ["WEB", "C++", "AI"]},
  ).json()
  assert created2["tags"] == ["web", "c++", "ai"]
  bookmarks = app_client.get("/api/bookmarks").json()
  norm_bookmarks = {b["id"]: b for b in bookmarks}
  assert norm_bookmarks[body["id"]]["tags"] == ["web", "c++"]
  assert norm_bookmarks[created2["id"]]["tags"] == ["web", "c++", "ai"]
