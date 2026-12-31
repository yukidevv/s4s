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

def test_new_db_has_bookmarks_and_tag_tables(db):
  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks", "tags", "bookmark_tags"}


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
  assert tables == {"bookmarks", "tags", "bookmark_tags"}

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
  assert tables == {"bookmarks", "tags", "bookmark_tags"}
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
  assert tables == {"bookmarks", "tags", "bookmark_tags"}
  db.conn.close()


# --- タグ機能 ---

def test_add_bookmark_with_tags(db):
  """タグ付き追加: 返り値と一覧に正規化済みタグが含まれる。"""
  link = "https://example.com/tagged"
  result = db.add_bookmark("タイトル", link, "example.com", tags=[" 仕事 ", "python", "仕事", ""])
  assert result["tags"] == ["仕事", "python"]
  bookmarks = db.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["tags"] == ["仕事", "python"]


def test_add_bookmark_without_tags_returns_empty_list(db):
  link = "https://example.com/a"
  result = db.add_bookmark("タイトル", link, "example.com")
  assert result["tags"] == []
  assert db.fetch_bookmarks()[0]["tags"] == []


def test_add_bookmark_existing_tags_none_keeps_and_list_replaces(db):
  link = "https://example.com/a"
  db.add_bookmark("タイトル", link, "example.com", tags=["既存"])
  # tags=None なら既存タグを維持
  result = db.add_bookmark("新タイトル", link, "example.com")
  assert result["tags"] == ["既存"]
  # リストなら置き換え（空リストで全削除）
  result = db.add_bookmark("新タイトル", link, "example.com", tags=["新タグ"])
  assert result["tags"] == ["新タグ"]
  result = db.add_bookmark("新タイトル", link, "example.com", tags=[])
  assert result["tags"] == []


def test_update_bookmark_tags_replace_clear_and_keep(db):
  link = "https://example.com/a"
  h = _hash(link)
  db.add_bookmark("タイトル", link, "example.com", tags=["a", "b"])
  # tags=None は据え置き
  assert db.update_bookmark(h, memo="メモ") is True
  assert db.fetch_bookmarks()[0]["tags"] == ["a", "b"]
  # リストで置き換え
  assert db.update_bookmark(h, tags=["c", "a"]) is True
  # 一覧の並び順は tags.id（タグ登録順）なので、既存タグ "a" が先に来る
  assert sorted(db.fetch_bookmarks()[0]["tags"]) == ["a", "c"]
  # 空リストで全削除
  assert db.update_bookmark(h, tags=[]) is True
  assert db.fetch_bookmarks()[0]["tags"] == []
  # 存在しないブックマークは False のまま
  assert db.update_bookmark("notexist", tags=["x"]) is False


def test_tags_normalization_lowercases_and_dedupes(db):
  """NFKC 変換・空白圧縮・小文字化して重複と空文字を除く。"""
  link = "https://example.com/a"
  result = db.add_bookmark(
    "タイトル", link, "example.com",
    tags=[" Web ", "web", "WEB", "ＷＥＢ", "  ", "", "Web"]
  )
  assert result["tags"] == ["web"]


def test_tags_normalization_nfkc_and_whitespace(db):
  """全角英数・記号は半角化し、連続空白（タブ・改行含む）は1つの半角空白にまとめる。"""
  link = "https://example.com/a"
  result = db.add_bookmark(
    "タイトル", link, "example.com",
    tags=["  JavaScript ", "C++", "日本語\t タグ", "ＡＩ", "a\n b", "c++", "A I"]
  )
  assert result["tags"] == ["javascript", "c++", "日本語 タグ", "ai", "a b", "a i"]
  # 一覧・fetch_tags も正規化後の名前を返す
  assert db.fetch_bookmarks()[0]["tags"] == ["javascript", "c++", "日本語 タグ", "ai", "a b", "a i"]
  assert db.fetch_tags(_hash(link)) == ["javascript", "c++", "日本語 タグ", "ai", "a b", "a i"]


def test_update_bookmark_tags_are_normalized(db):
  link = "https://example.com/a"
  h = _hash(link)
  db.add_bookmark("タイトル", link, "example.com")
  assert db.update_bookmark(h, tags=[" ＷＥＢ ", "Web", "ＡＩ"]) is True
  assert db.fetch_bookmarks()[0]["tags"] == ["web", "ai"]


def test_migrate_unnormalized_tags_merges_and_cleans_up(tmp_path):
  """旧タグ混在DBを開くと正規化・統合され、未使用タグと空タグが削除される。"""
  db_path = str(tmp_path / "migrate_tags.db")
  link_a = "https://example.com/a"
  link_b = "https://example.com/b"
  conn = sqlite3.connect(db_path)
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
  conn.execute("CREATE TABLE tags (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE)")
  conn.execute("""
    CREATE TABLE bookmark_tags (
      url_2_hash TEXT NOT NULL,
      tag_id     INTEGER NOT NULL,
      PRIMARY KEY (url_2_hash, tag_id)
    )
  """)
  for link, title, memo in [(link_a, "A", "メモA"), (link_b, "B", "メモB")]:
    conn.execute(
      "INSERT INTO bookmarks (url_2_hash, title, link, domain, memo) VALUES (?, ?, ?, ?, ?)",
      (_hash(link), title, link, "example.com", memo)
    )
  tags = [
    (1, " Web "),
    (2, "web"),
    (3, "ＷＥＢ"),
    (4, "Old"),
    (5, "  "),
    (6, "日本語 タグ"),
    (7, "Unused"),
  ]
  conn.executemany("INSERT INTO tags (id, name) VALUES (?, ?)", tags)
  conn.executemany(
    "INSERT INTO bookmark_tags (url_2_hash, tag_id) VALUES (?, ?)",
    [
      (_hash(link_a), 1),
      (_hash(link_a), 2),
      (_hash(link_a), 3),
      (_hash(link_a), 5),
      (_hash(link_a), 6),
      (_hash(link_b), 2),
      (_hash(link_b), 4),
    ],
  )
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  bookmarks = {b["id"]: b for b in db.fetch_bookmarks()}
  assert set(bookmarks) == {_hash(link_a), _hash(link_b)}
  assert bookmarks[_hash(link_a)]["title"] == "A"
  assert bookmarks[_hash(link_a)]["memo"] == "メモA"
  assert bookmarks[_hash(link_b)]["memo"] == "メモB"
  assert bookmarks[_hash(link_a)]["tags"] == ["web", "日本語 タグ"]
  assert sorted(bookmarks[_hash(link_b)]["tags"]) == ["old", "web"]

  # tags テーブルには正規化後の名前だけが残り、未使用タグ・空タグは消えている
  remaining = {r[0] for r in db.conn.execute("SELECT name FROM tags").fetchall()}
  assert remaining == {"web", "old", "日本語 タグ"}
  # bookmark_tags に重複関連は無い
  dup = db.conn.execute(
    "SELECT url_2_hash, tag_id, COUNT(*) FROM bookmark_tags GROUP BY url_2_hash, tag_id HAVING COUNT(*) > 1"
  ).fetchall()
  assert dup == []
  # 再起動しても同じ結果（冪等）
  db.conn.close()
  db2 = StartsDB(db_path=db_path)
  assert {b["id"] for b in db2.fetch_bookmarks()} == {_hash(link_a), _hash(link_b)}
  db2.conn.close()


def test_delete_bookmark_cleans_bookmark_tags_and_unused_tags(db):
  link_a = "https://example.com/a"
  link_b = "https://example.com/b"
  db.add_bookmark("A", link_a, "example.com", tags=["共通", "Aのみ"])
  db.add_bookmark("B", link_b, "example.com", tags=["共通"])
  assert db.delete_bookmark(_hash(link_a)) is True
  # A の関連行と未使用タグ「Aのみ」は削除され、B の「共通」は残る
  remaining_tags = {r[0] for r in db.conn.execute("SELECT name FROM tags").fetchall()}
  assert remaining_tags == {"共通"}
  assert db.conn.execute("SELECT COUNT(*) FROM bookmark_tags WHERE url_2_hash = ?", (_hash(link_a),)).fetchone()[0] == 0
  assert db.fetch_bookmarks()[0]["tags"] == ["共通"]


def test_update_tags_cleans_unused_tags(db):
  link_a = "https://example.com/a"
  link_b = "https://example.com/b"
  db.add_bookmark("A", link_a, "example.com", tags=["共通", "旧A"])
  db.add_bookmark("B", link_b, "example.com", tags=["共通"])
  db.update_bookmark(_hash(link_a), tags=["新A"])
  remaining_tags = {r[0] for r in db.conn.execute("SELECT name FROM tags").fetchall()}
  assert remaining_tags == {"共通", "新a"}


def test_open_existing_db_without_tag_tables_adds_them(tmp_path):
  """bookmarks のみの既存DBを開いてもタグテーブルが追加され、既存データが残る。"""
  db_path = str(tmp_path / "legacy.db")
  link = "https://example.com/a"
  conn = sqlite3.connect(db_path)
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
    (_hash(link), "既存タイトル", link, "example.com", "既存メモ")
  )
  conn.commit()
  conn.close()

  db = StartsDB(db_path=db_path)
  tables = {
    r[0] for r in db.conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
  }
  assert tables == {"bookmarks", "tags", "bookmark_tags"}
  bookmarks = db.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["title"] == "既存タイトル"
  assert bookmarks[0]["memo"] == "既存メモ"
  assert bookmarks[0]["tags"] == []
  # 既存ブックマークにタグを付けられる
  assert db.update_bookmark(_hash(link), tags=["後付け"]) is True
  assert db.fetch_bookmarks()[0]["tags"] == ["後付け"]
  db.conn.close()
