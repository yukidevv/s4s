"""StartsDB の DB 操作に関するテスト。"""

import sqlite3

from db.db import StartsDB


def _hash(link):
  # 本体のハッシュ方式に追従させるため StartsDB._hash に委譲する
  return StartsDB._hash(link)


# --- bookmarks の CRUD ---

def test_add_bookmark_new(db):
  """新規ブックマークは url_2_hash をキーに保存される。"""
  link = "https://example.com/a"
  result = db.add_bookmark(
    "タイトル", link, "example.com", memo="メモ", image_url="https://example.com/img.png"
  )
  assert result["created"] is True
  assert result["id"] == _hash(link)
  assert result["title"] == "タイトル"
  assert result["link"] == link
  assert result["domain"] == "example.com"
  assert result["memo"] == "メモ"
  assert result["image_url"] == "https://example.com/img.png"

  bookmarks = db.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["id"] == _hash(link)
  assert bookmarks[0]["memo"] == "メモ"


def test_add_bookmark_existing_updates_fields_and_keeps_memo(db):
  """既存 URL への追加は空でない title/domain/image_url を更新し、memo は保持する。"""
  link = "https://example.com/a"
  db.add_bookmark(
    "旧タイトル", link, "old.example", memo="大事なメモ", image_url="https://img.example/old.png"
  )
  result = db.add_bookmark("新タイトル", link, "example.com", memo="上書きされない", image_url=None)
  assert result["created"] is False
  assert result["title"] == "新タイトル"
  assert result["domain"] == "example.com"
  assert result["memo"] == "大事なメモ"
  assert result["image_url"] == "https://img.example/old.png"
  assert len(db.fetch_bookmarks()) == 1

  # 空文字の title では既存タイトルを上書きしない
  result2 = db.add_bookmark("", link, "example.com", image_url="https://img.example/new.png")
  assert result2["title"] == "新タイトル"
  assert result2["image_url"] == "https://img.example/new.png"


def test_fetch_bookmarks_order_desc(db):
  """fetch_bookmarks は created_at の新しい順で返す。"""
  link_a = "https://example.com/a"
  link_b = "https://example.com/b"
  db.add_bookmark("古い", link_a, "example.com")
  db.add_bookmark("新しい", link_b, "example.com")
  db.conn.execute(
    "UPDATE bookmarks SET created_at = '2026-01-01 00:00:00' WHERE url_2_hash = ?",
    (_hash(link_a),)
  )
  db.conn.execute(
    "UPDATE bookmarks SET created_at = '2026-01-02 00:00:00' WHERE url_2_hash = ?",
    (_hash(link_b),)
  )
  db.conn.commit()
  assert [b["title"] for b in db.fetch_bookmarks()] == ["新しい", "古い"]


def test_update_bookmark_updates_only_specified_fields(db):
  link = "https://example.com/a"
  db.add_bookmark("旧タイトル", link, "example.com", memo="旧メモ")

  assert db.update_bookmark(_hash(link), title="新タイトル") is True
  bookmark = db.fetch_bookmarks()[0]
  assert bookmark["title"] == "新タイトル"
  assert bookmark["memo"] == "旧メモ"
  assert bookmark["updated_at"] is not None

  assert db.update_bookmark(_hash(link), memo="新メモ") is True
  bookmark = db.fetch_bookmarks()[0]
  assert bookmark["title"] == "新タイトル"
  assert bookmark["memo"] == "新メモ"

  # 空文字の memo はクリアとして反映される
  assert db.update_bookmark(_hash(link), memo="") is True
  assert db.fetch_bookmarks()[0]["memo"] == ""


def test_update_bookmark_missing_returns_false(db):
  assert db.update_bookmark("notexist", title="新タイトル") is False


def test_delete_bookmark_is_physical(db):
  """delete_bookmark はレコードを物理削除する。"""
  link = "https://example.com/a"
  db.add_bookmark("タイトル", link, "example.com")
  assert db.delete_bookmark(_hash(link)) is True
  assert db.fetch_bookmarks() == []
  row = db.conn.execute(
    "SELECT COUNT(*) FROM bookmarks WHERE url_2_hash = ?", (_hash(link),)
  ).fetchone()
  assert row[0] == 0


def test_delete_bookmark_missing_returns_false(db):
  assert db.delete_bookmark("notexist") is False


# --- 新規DBのスキーマ ---

def test_new_db_has_only_bookmarks_table(db):
  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks"}


# --- 旧RSSリーダーDBからの移行 ---

def _create_old_db(db_path, with_saved=True):
  """旧スキーマ（feeds/sources/push_subscriptions）のDBを作る。"""
  conn = sqlite3.connect(db_path)
  saved_col = "saved INTEGER NOT NULL DEFAULT 0," if with_saved else ""
  conn.execute(f"""
    CREATE TABLE feeds (
      url_2_hash  TEXT PRIMARY KEY,
      title       TEXT,
      link        TEXT,
      domain      TEXT,
      source_name TEXT,
      read        INTEGER NOT NULL DEFAULT 0,
      {saved_col}
      created_at  TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
    )
  """)
  conn.execute("""
    CREATE TABLE sources (
      url        TEXT PRIMARY KEY,
      domain     TEXT,
      name       TEXT,
      created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
    )
  """)
  conn.execute("""
    CREATE TABLE push_subscriptions (
      endpoint   TEXT PRIMARY KEY,
      p256dh     TEXT NOT NULL,
      auth       TEXT NOT NULL,
      created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
    )
  """)
  return conn


def test_migrate_saved_feeds_to_bookmarks_and_drop_old_tables(tmp_path):
  """旧 feeds.saved=1 は bookmarks へ移行され、旧テーブルは削除される。"""
  db_path = str(tmp_path / "migrate.db")
  conn = _create_old_db(db_path)
  saved_link = "https://example.com/saved"
  unsaved_link = "https://example.com/unsaved"
  conn.execute(
    "INSERT INTO feeds (url_2_hash, title, link, domain, source_name, read, saved) VALUES (?, ?, ?, ?, ?, 0, 1)",
    (_hash(saved_link), "保存記事", saved_link, "example.com", "ソース")
  )
  conn.execute(
    "INSERT INTO feeds (url_2_hash, title, link, domain, source_name, read, saved) VALUES (?, ?, ?, ?, ?, 0, 0)",
    (_hash(unsaved_link), "未保存記事", unsaved_link, "example.com", "ソース")
  )
  conn.execute(
    "INSERT INTO sources (url, domain, name) VALUES ('https://example.com/feed', 'example.com', 'ソース')"
  )
  conn.execute(
    "INSERT INTO push_subscriptions (endpoint, p256dh, auth) VALUES ('https://push.example/1', 'k', 'a')"
  )
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  bookmarks = db.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["id"] == _hash(saved_link)
  assert bookmarks[0]["title"] == "保存記事"
  assert bookmarks[0]["link"] == saved_link
  assert bookmarks[0]["domain"] == "example.com"

  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks"}

  # 削除して再起動しても旧データから復活しない
  assert db.delete_bookmark(_hash(saved_link)) is True
  db.conn.close()
  db2 = StartsDB(db_path=db_path)
  assert db2.fetch_bookmarks() == []
  db2.conn.close()


def test_migration_keeps_existing_bookmark_memo(tmp_path):
  """移行先に既存ブックマークがある場合は INSERT OR IGNORE で既存データを優先する。"""
  db_path = str(tmp_path / "migrate_existing.db")
  link = "https://example.com/a"
  conn = _create_old_db(db_path)
  conn.execute(
    "INSERT INTO feeds (url_2_hash, title, link, domain, source_name, read, saved) VALUES (?, ?, ?, ?, ?, 1, 1)",
    (_hash(link), "旧タイトル", link, "example.com", "ソース")
  )
  conn.execute("""
    CREATE TABLE bookmarks (
      url_2_hash TEXT PRIMARY KEY,
      title      TEXT,
      link       TEXT,
      domain     TEXT,
      memo       TEXT,
      image_url  TEXT,
      created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours')),
      updated_at TIMESTAMP
    )
  """)
  conn.execute(
    "INSERT INTO bookmarks (url_2_hash, title, link, domain, memo) VALUES (?, ?, ?, ?, ?)",
    (_hash(link), "既存ブックマーク", link, "example.com", "大事なメモ")
  )
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  bookmarks = db.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["title"] == "既存ブックマーク"
  assert bookmarks[0]["memo"] == "大事なメモ"
  db.conn.close()


def test_old_db_without_saved_column_migrates_without_error(tmp_path):
  """feeds に saved 列が無い古いDBでもエラーにならず旧テーブルを削除する。"""
  db_path = str(tmp_path / "old_no_saved.db")
  conn = _create_old_db(db_path, with_saved=False)
  conn.execute(
    "INSERT INTO feeds (url_2_hash, title, link, domain, source_name, read) VALUES (?, ?, ?, ?, ?, 0)",
    (_hash("https://example.com/a"), "記事", "https://example.com/a", "example.com", "ソース")
  )
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  assert db.fetch_bookmarks() == []
  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks"}
  db.conn.close()


def test_leftover_old_tables_are_dropped_even_without_feeds(tmp_path):
  """feeds が無く sources / push_subscriptions だけ残っていても削除する。"""
  db_path = str(tmp_path / "leftover.db")
  conn = sqlite3.connect(db_path)
  conn.execute("CREATE TABLE sources (url TEXT PRIMARY KEY, domain TEXT, name TEXT, created_at TIMESTAMP)")
  conn.execute("CREATE TABLE push_subscriptions (endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TIMESTAMP)")
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks"}
  db.conn.close()
