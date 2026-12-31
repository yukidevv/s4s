import sqlite3
import os
import hashlib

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
    self.conn.commit()

  @staticmethod
  def _hash(link):
    return hashlib.md5(link.encode()).hexdigest()

  @staticmethod
  def _bookmark_dict(r):
    return {
      "id": r[0],
      "title": r[1],
      "link": r[2],
      "domain": r[3],
      "memo": r[4],
      "image_url": r[5],
      "created_at": r[6],
      "updated_at": r[7],
    }

  def add_bookmark(self, title, link, domain, memo=None, image_url=None):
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
    self.conn.commit()
    r = self.conn.execute(
      "SELECT url_2_hash, title, link, domain, memo, image_url, created_at, updated_at FROM bookmarks WHERE url_2_hash = ?",
      (content_hash,)
    ).fetchone()
    result = self._bookmark_dict(r)
    result["created"] = created
    return result

  def fetch_bookmarks(self):
    res = self.conn.execute(
      "SELECT url_2_hash, title, link, domain, memo, image_url, created_at, updated_at FROM bookmarks ORDER BY created_at DESC"
    ).fetchall()
    return [self._bookmark_dict(r) for r in res]

  def update_bookmark(self, url_2_hash: str, title=None, memo=None) -> bool:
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
    self.conn.commit()
    return cur.rowcount > 0

  def delete_bookmark(self, url_2_hash: str) -> bool:
    cur = self.conn.execute("DELETE FROM bookmarks WHERE url_2_hash = ?", (url_2_hash,))
    self.conn.commit()
    return cur.rowcount > 0
