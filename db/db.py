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
        CREATE TABLE IF NOT EXISTS feeds
        (
          url_2_hash  TEXT PRIMARY KEY,
          title       TEXT,
          link        TEXT,
          domain      TEXT,
          source_name TEXT,
          read        INTEGER NOT NULL DEFAULT 0,
          created_at  TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
        )
      """)
      self.conn.execute("""
        CREATE TABLE IF NOT EXISTS sources
        (
          url        TEXT PRIMARY KEY,
          domain     TEXT,
          name       TEXT,
          created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
        )
      """)
      self.conn.execute("""
        CREATE TABLE IF NOT EXISTS push_subscriptions
        (
          endpoint   TEXT PRIMARY KEY,
          p256dh     TEXT NOT NULL,
          auth       TEXT NOT NULL,
          created_at TIMESTAMP DEFAULT (datetime('now', '+9 hours'))
        )
      """)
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
      try:
        self.conn.execute("ALTER TABLE feeds ADD COLUMN saved INTEGER NOT NULL DEFAULT 0")
      except Exception:
        pass
      # 旧 feeds.saved=1 を bookmarks へ冪等に移行し、移行後は saved フラグを落とす。
      # 削除済みブックマークが再起動時に復活しないよう、saved=0 にしないと次回も移行対象になる。
      self.conn.execute("""
        INSERT OR IGNORE INTO bookmarks (url_2_hash, title, link, domain, created_at)
        SELECT url_2_hash, title, link, domain, created_at FROM feeds WHERE saved = 1
      """)
      self.conn.execute("UPDATE feeds SET saved = 0, read = 1 WHERE saved = 1")
      self.conn.commit()

  @staticmethod
  def _hash(link):
    return hashlib.md5(link.encode()).hexdigest()

  def register_feed(self, title, link, domain, source_name):
    content_hash = self._hash(link)
    self.conn.execute("INSERT INTO feeds (url_2_hash, title, link, domain, source_name) VALUES (?, ?, ?, ?, ?)", (content_hash, title, link, domain, source_name))
    self.conn.commit()

  def fetch_all(self):
    res = self.conn.execute("SELECT url_2_hash from feeds").fetchall()
    return {r[0] for r in res}

  def fetch_entries(self):
    res = self.conn.execute(
      "SELECT url_2_hash, title, link, source_name, domain, created_at FROM feeds WHERE read = 0 ORDER BY created_at DESC"
    ).fetchall()
    return [{"id": r[0], "title": r[1], "link": r[2], "source_name": r[3], "domain": r[4], "created_at": r[5]} for r in res]

  def get_feed(self, url_2_hash: str):
    r = self.conn.execute(
      "SELECT url_2_hash, title, link, domain, source_name, created_at FROM feeds WHERE url_2_hash = ?",
      (url_2_hash,)
    ).fetchone()
    if r is None:
      return None
    return {"id": r[0], "title": r[1], "link": r[2], "domain": r[3], "source_name": r[4], "created_at": r[5]}

  def delete_entry(self, url_2_hash: str) -> bool:
    cur = self.conn.execute("UPDATE feeds SET read = 1 WHERE url_2_hash = ?", (url_2_hash,))
    self.conn.commit()
    return cur.rowcount > 0

  def mark_all_read(self) -> int:
    cur = self.conn.execute("UPDATE feeds SET read = 1 WHERE read = 0")
    self.conn.commit()
    return cur.rowcount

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

  def add_source(self, url, domain, name):
    self.conn.execute("INSERT OR IGNORE INTO sources (url, domain, name) VALUES (?, ?, ?)", (url, domain, name))
    self.conn.commit()

  def get_sources(self):
    res = self.conn.execute("SELECT url, domain, name, created_at FROM sources ORDER BY created_at").fetchall()
    return [{"url": r[0], "domain": r[1], "name": r[2], "created_at": r[3]} for r in res]

  def rename_source(self, url, name):
    cur = self.conn.execute("UPDATE sources SET name = ? WHERE url = ?", (name, url))
    if cur.rowcount > 0:
      self.conn.execute(
        "UPDATE feeds SET source_name = ? WHERE domain = (SELECT domain FROM sources WHERE url = ?)",
        (name, url)
      )
    self.conn.commit()
    return cur.rowcount > 0

  def delete_source(self, url):
    self.conn.execute("DELETE FROM feeds WHERE domain = (SELECT domain FROM sources WHERE url = ?)", (url,))
    cur = self.conn.execute("DELETE FROM sources WHERE url = ?", (url,))
    self.conn.commit()
    return cur.rowcount > 0

  def add_push_subscription(self, endpoint, p256dh, auth):
    self.conn.execute(
      "INSERT OR REPLACE INTO push_subscriptions (endpoint, p256dh, auth) VALUES (?, ?, ?)",
      (endpoint, p256dh, auth)
    )
    self.conn.commit()

  def delete_push_subscription(self, endpoint):
    self.conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
    self.conn.commit()

  def get_push_subscriptions(self):
    res = self.conn.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions").fetchall()
    return [{"endpoint": r[0], "p256dh": r[1], "auth": r[2]} for r in res]