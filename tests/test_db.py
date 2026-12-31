"""StartsDB の DB 操作に関するテスト。"""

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


def test_get_feed(db):
  link = "https://example.com/a"
  db.register_feed("記事", link, "example.com", "ソース")
  feed = db.get_feed(_hash(link))
  assert feed["id"] == _hash(link)
  assert feed["title"] == "記事"
  assert feed["link"] == link
  assert feed["domain"] == "example.com"
  assert feed["source_name"] == "ソース"
  assert db.get_feed("notexist") is None


def test_migrate_saved_feeds_to_bookmarks_once(tmp_path):
  """旧 feeds.saved=1 は起動時に bookmarks へ移行され、削除後も再起動で復活しない。"""
  db_path = str(tmp_path / "migrate.db")
  link = "https://example.com/a"
  db1 = StartsDB(db_path=db_path)
  db1.register_feed("保存記事", link, "example.com", "ソース")
  db1.conn.execute("UPDATE feeds SET saved = 1 WHERE url_2_hash = ?", (_hash(link),))
  db1.conn.commit()
  db1.conn.close()

  db2 = StartsDB(db_path=db_path)
  bookmarks = db2.fetch_bookmarks()
  assert len(bookmarks) == 1
  assert bookmarks[0]["id"] == _hash(link)
  assert bookmarks[0]["title"] == "保存記事"
  assert bookmarks[0]["link"] == link
  row = db2.conn.execute(
    "SELECT read, saved FROM feeds WHERE url_2_hash = ?", (_hash(link),)
  ).fetchone()
  assert row == (1, 0)
  assert db2.fetch_entries() == []
  assert db2.delete_bookmark(_hash(link)) is True
  db2.conn.close()

  # 再起動しても移行元の saved は落ちているため復活しない
  db3 = StartsDB(db_path=db_path)
  assert db3.fetch_bookmarks() == []
  db3.conn.close()


# --- ソフト削除セマンティクス ---

def test_delete_entry_soft(db):
  """delete_entry は read=1 を立てるソフト削除。"""
  link = "https://example.com/a"
  db.register_feed("t", link, "example.com", "s")
  assert db.delete_entry(_hash(link)) is True
  row = db.conn.execute(
    "SELECT read FROM feeds WHERE url_2_hash = ?", (_hash(link),)
  ).fetchone()
  assert row[0] == 1


def test_delete_entry_missing_returns_false(db):
  assert db.delete_entry("notexist") is False


# --- fetch_entries のフィルタ ---

def test_fetch_entries_filters_read(db):
  """fetch_entries は read=0 のみ返す。"""
  db.register_feed("unread", "https://example.com/1", "example.com", "s")
  db.register_feed("done", "https://example.com/3", "example.com", "s")
  db.delete_entry(_hash("https://example.com/3"))  # read=1 → 除外
  entries = db.fetch_entries()
  titles = {e["title"] for e in entries}
  assert titles == {"unread"}


# --- delete_source の domain カスケード削除 ---

def test_delete_source_cascades_by_domain(db):
  """delete_source は同一 domain の feeds を全削除し、別 domain は残す。"""
  db.add_source("https://example.com/feed", "example.com", "Example")
  db.register_feed("a", "https://example.com/a", "example.com", "Example")
  db.register_feed("b", "https://example.com/b", "example.com", "Example")
  db.register_feed("other", "https://other.com/x", "other.com", "Other")
  assert db.delete_source("https://example.com/feed") is True
  remaining = db.conn.execute("SELECT domain FROM feeds").fetchall()
  domains = {r[0] for r in remaining}
  assert domains == {"other.com"}
  # source も消える
  assert db.get_sources() == []


def test_delete_source_missing_returns_false(db):
  assert db.delete_source("https://notexist.com/feed") is False


# --- rename_source ---

def test_rename_source_updates_name_and_feeds(db):
  """rename_source は sources.name と同一 domain の feeds.source_name を両方更新する。"""
  db.add_source("https://example.com/feed", "example.com", "旧名")
  db.register_feed("a", "https://example.com/a", "example.com", "旧名")
  db.register_feed("b", "https://example.com/b", "example.com", "旧名")
  db.register_feed("other", "https://other.com/x", "other.com", "Other")

  assert db.rename_source("https://example.com/feed", "新名") is True

  # sources.name が更新される
  name = db.conn.execute(
    "SELECT name FROM sources WHERE url = ?", ("https://example.com/feed",)
  ).fetchone()[0]
  assert name == "新名"

  # 同一 domain の feeds.source_name も更新される
  updated = db.conn.execute(
    "SELECT source_name FROM feeds WHERE domain = ?", ("example.com",)
  ).fetchall()
  assert {r[0] for r in updated} == {"新名"}

  # 別 domain の feeds は巻き添えにしない
  other = db.conn.execute(
    "SELECT source_name FROM feeds WHERE domain = ?", ("other.com",)
  ).fetchone()[0]
  assert other == "Other"


def test_rename_source_missing_returns_false(db):
  assert db.rename_source("https://notexist.com/feed", "新名") is False


def test_rename_source_updates_all_feeds_of_same_domain(db):
  """feeds は domain でひも付くため、同一 domain の別 source の記事も巻き添えで更新される（既知の性質）。"""
  db.add_source("https://example.com/feed1", "example.com", "ソース1")
  db.add_source("https://example.com/feed2", "example.com", "ソース2")
  db.register_feed("a", "https://example.com/a", "example.com", "ソース1")
  db.register_feed("b", "https://example.com/b", "example.com", "ソース2")

  assert db.rename_source("https://example.com/feed1", "新名") is True

  # 同一 domain の feeds は source を問わず全て新名になる
  names = db.conn.execute(
    "SELECT source_name FROM feeds WHERE domain = ?", ("example.com",)
  ).fetchall()
  assert {r[0] for r in names} == {"新名"}
  # sources 側は rename した source のみ更新される
  n2 = db.conn.execute(
    "SELECT name FROM sources WHERE url = ?", ("https://example.com/feed2",)
  ).fetchone()[0]
  assert n2 == "ソース2"


# --- mark_all_read（新着の一括既読化） ---

def _read_saved(db, link):
  return db.conn.execute(
    "SELECT read, saved FROM feeds WHERE url_2_hash = ?", (_hash(link),)
  ).fetchone()


def test_mark_all_read_marks_unread_and_returns_count(db):
  db.register_feed("a", "https://example.com/a", "example.com", "ソース")
  db.register_feed("b", "https://example.com/b", "example.com", "ソース")

  assert db.mark_all_read() == 2
  assert db.fetch_entries() == []
  assert _read_saved(db, "https://example.com/a") == (1, 0)
  assert _read_saved(db, "https://example.com/b") == (1, 0)


def test_mark_all_read_does_not_touch_bookmarks(db):
  """mark_all_read は bookmarks テーブルには影響しない。"""
  db.register_feed("新着", "https://example.com/a", "example.com", "ソース")
  db.add_bookmark("保存", "https://example.com/b", "example.com")

  assert db.mark_all_read() == 1
  assert [b["link"] for b in db.fetch_bookmarks()] == ["https://example.com/b"]


def test_mark_all_read_excludes_already_read_from_count(db):
  db.register_feed("既読", "https://example.com/a", "example.com", "ソース")
  db.register_feed("未読", "https://example.com/b", "example.com", "ソース")
  db.delete_entry(_hash("https://example.com/a"))

  assert db.mark_all_read() == 1


def test_mark_all_read_no_targets_returns_zero(db):
  assert db.mark_all_read() == 0
