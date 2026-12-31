import sqlite3
import os
import hashlib
import re
import unicodedata

class StartsDB:
  def __init__(self, db_path=None):
    if db_path is None:
      base_dir = os.path.dirname(os.path.abspath(__file__))
      db_path = os.path.join(base_dir, "..", "data", "stars.db")
    self.db_path = db_path
    self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
    self._init_db()

  def _init_db(self):
    self.conn.execute("PRAGMA journal_mode=WAL;")
    self.conn.execute("""
      CREATE TABLE IF NOT EXISTS bookmarks
      (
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
    self.conn.execute("""
      CREATE TABLE IF NOT EXISTS tags
      (
        id   INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE
      )
    """)
    self.conn.execute("""
      CREATE TABLE IF NOT EXISTS bookmark_tags
      (
        url_2_hash TEXT NOT NULL,
        tag_id     INTEGER NOT NULL,
        PRIMARY KEY (url_2_hash, tag_id)
      )
    """)
    # 旧RSSリーダー時代のDBからの移行: 旧 feeds.saved=1 を bookmarks にコピーしてから
    # 旧テーブルを削除する。新規DBでは旧テーブルが存在しないので何もしない。
    old_tables = {
      r[0] for r in self.conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('feeds', 'sources', 'push_subscriptions')"
      ).fetchall()
    }
    if "feeds" in old_tables:
      # 古いDBには saved 列が無い場合があるので PRAGMA で確認する
      columns = {r[1] for r in self.conn.execute("PRAGMA table_info(feeds)").fetchall()}
      if "saved" in columns:
        self.conn.execute("""
          INSERT OR IGNORE INTO bookmarks (url_2_hash, title, link, domain, created_at)
          SELECT url_2_hash, title, link, domain, created_at FROM feeds WHERE saved = 1
        """)
    if old_tables:
      self.conn.execute("DROP TABLE IF EXISTS feeds")
      self.conn.execute("DROP TABLE IF EXISTS sources")
      self.conn.execute("DROP TABLE IF EXISTS push_subscriptions")
    self._migrate_tag_names()
    self.conn.commit()

  @staticmethod
  def _hash(link):
    return hashlib.md5(link.encode()).hexdigest()

  @staticmethod
  def _normalize_tag_name(tag):
    """タグ名1つを正規化する（NFKC・連続空白の圧縮・前後空白除去・小文字化）。"""
    if tag is None:
      return ""
    name = unicodedata.normalize("NFKC", str(tag))
    name = re.sub(r"\s+", " ", name).strip()
    return name.lower()

  @classmethod
  def _normalize_tags(cls, tags):
    """タグ名を正規化して重複を除去する（元の順序を保持）。"""
    if tags is None:
      return []
    seen = set()
    result = []
    for tag in tags:
      name = cls._normalize_tag_name(tag)
      if not name or name in seen:
        continue
      seen.add(name)
      result.append(name)
    return result

  def _migrate_tag_names(self):
    """既存タグ名を正規化・統合し、空になったタグや未使用タグを削除する。"""
    rows = self.conn.execute("SELECT id, name FROM tags ORDER BY id").fetchall()
    for old_id, raw_name in rows:
      norm = self._normalize_tag_name(raw_name)
      if not norm:
        self.conn.execute("DELETE FROM bookmark_tags WHERE tag_id = ?", (old_id,))
        self.conn.execute("DELETE FROM tags WHERE id = ?", (old_id,))
        continue
      if norm == raw_name:
        continue
      # 正規化後のタグが既にあればそれに統合し、無ければ新規作成する
      self.conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (norm,))
      target_id = self.conn.execute(
        "SELECT id FROM tags WHERE name = ?", (norm,)
      ).fetchone()[0]
      self.conn.execute(
        "INSERT OR IGNORE INTO bookmark_tags (url_2_hash, tag_id) SELECT url_2_hash, ? FROM bookmark_tags WHERE tag_id = ?",
        (target_id, old_id)
      )
      self.conn.execute("DELETE FROM bookmark_tags WHERE tag_id = ?", (old_id,))
      self.conn.execute("DELETE FROM tags WHERE id = ?", (old_id,))
    self._cleanup_unused_tags()

  @staticmethod
  def _bookmark_dict(r, tags=None):
    return {
      "id": r[0],
      "title": r[1],
      "link": r[2],
      "domain": r[3],
      "memo": r[4],
      "image_url": r[5],
      "created_at": r[6],
      "updated_at": r[7],
      "tags": list(tags or []),
    }

  def _set_tags(self, url_2_hash, tags):
    """ブックマークのタグを正規化して置き換え、未使用タグを掃除する（commitは呼び出し側）。"""
    names = self._normalize_tags(tags)
    self.conn.execute("DELETE FROM bookmark_tags WHERE url_2_hash = ?", (url_2_hash,))
    for name in names:
      self.conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
      tag_id = self.conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()[0]
      self.conn.execute(
        "INSERT OR IGNORE INTO bookmark_tags (url_2_hash, tag_id) VALUES (?, ?)",
        (url_2_hash, tag_id)
      )
    self._cleanup_unused_tags()

  def _cleanup_unused_tags(self):
    self.conn.execute(
      "DELETE FROM tags WHERE id NOT IN (SELECT DISTINCT tag_id FROM bookmark_tags)"
    )

  def _tags_by_hash(self, hashes):
    """複数ブックマークのタグ名を一括取得する（N+1回避）。"""
    if not hashes:
      return {}
    placeholders = ",".join("?" for _ in hashes)
    rows = self.conn.execute(
      f"""
        SELECT bt.url_2_hash, t.name
        FROM bookmark_tags bt
        JOIN tags t ON t.id = bt.tag_id
        WHERE bt.url_2_hash IN ({placeholders})
        ORDER BY t.id
      """,
      hashes
    ).fetchall()
    result = {h: [] for h in hashes}
    for url_2_hash, name in rows:
      result[url_2_hash].append(name)
    return result

  def fetch_tags(self, url_2_hash):
    """ブックマークのタグ名リストを返す。"""
    rows = self.conn.execute(
      """
        SELECT t.name
        FROM bookmark_tags bt
        JOIN tags t ON t.id = bt.tag_id
        WHERE bt.url_2_hash = ?
        ORDER BY t.id
      """,
      (url_2_hash,)
    ).fetchall()
    return [r[0] for r in rows]

  def add_bookmark(self, title, link, domain, memo=None, image_url=None, tags=None):
    content_hash = self._hash(link)
    existing = self.conn.execute(
      "SELECT title, domain, memo, image_url FROM bookmarks WHERE url_2_hash = ?",
      (content_hash,)
    ).fetchone()
    created = existing is None
    if created:
      self.conn.execute(
        "INSERT INTO bookmarks (url_2_hash, title, link, domain, memo, image_url) VALUES (?, ?, ?, ?, ?, ?)",
        (content_hash, title, link, domain, memo, image_url)
      )
    else:
      # 既存ブックマークは空でない title/domain/image_url のみ更新し、memo は保持する
      new_title = title if title else existing[0]
      new_domain = domain if domain else existing[1]
      new_image_url = image_url if image_url else existing[3]
      self.conn.execute(
        "UPDATE bookmarks SET title = ?, domain = ?, image_url = ?, updated_at = datetime('now', '+9 hours') WHERE url_2_hash = ?",
        (new_title, new_domain, new_image_url, content_hash)
      )
    # tags is None なら既存タグを変更しない。リスト（空リスト含む）ならその内容に置き換える
    if tags is not None:
      self._set_tags(content_hash, tags)
    self.conn.commit()
    r = self.conn.execute(
      "SELECT url_2_hash, title, link, domain, memo, image_url, created_at, updated_at FROM bookmarks WHERE url_2_hash = ?",
      (content_hash,)
    ).fetchone()
    result = self._bookmark_dict(r, self.fetch_tags(content_hash))
    result["created"] = created
    return result

  def fetch_bookmarks(self):
    res = self.conn.execute(
      "SELECT url_2_hash, title, link, domain, memo, image_url, created_at, updated_at FROM bookmarks ORDER BY created_at DESC"
    ).fetchall()
    tags_by_hash = self._tags_by_hash([r[0] for r in res])
    return [self._bookmark_dict(r, tags_by_hash.get(r[0])) for r in res]

  def update_bookmark(self, url_2_hash: str, title=None, memo=None, tags=None) -> bool:
    fields = []
    params = []
    if title is not None:
      fields.append("title = ?")
      params.append(title)
    if memo is not None:
      fields.append("memo = ?")
      params.append(memo)
    fields.append("updated_at = datetime('now', '+9 hours')")
    params.append(url_2_hash)
    cur = self.conn.execute(
      f"UPDATE bookmarks SET {', '.join(fields)} WHERE url_2_hash = ?",
      params
    )
    exists = cur.rowcount > 0
    if exists and tags is not None:
      self._set_tags(url_2_hash, tags)
    self.conn.commit()
    return exists

  def delete_bookmark(self, url_2_hash: str) -> bool:
    cur = self.conn.execute("DELETE FROM bookmarks WHERE url_2_hash = ?", (url_2_hash,))
    self.conn.execute("DELETE FROM bookmark_tags WHERE url_2_hash = ?", (url_2_hash,))
    self._cleanup_unused_tags()
    self.conn.commit()
    return cur.rowcount > 0
