import feedparser
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin


def discover_feed(url: str) -> dict:
  """
  URLがフィードであればそのまま使う。
  HTMLページであれば <link rel="alternate"> からフィードURLを探す。
  見つからなければ ValueError を送出する。
  戻り値: {"url": feed_url, "name": feed_title}
  """
  d = feedparser.parse(url)
  if d.entries or d.feed.get("title"):
    return {"url": url, "name": d.feed.get("title", "")}

  try:
    resp = requests.get(url, timeout=10, headers={"User-Agent": "starts/1.0"})
    resp.raise_for_status()
  except requests.RequestException as e:
    raise ValueError(f"URLへのアクセスに失敗しました: {e}")

  soup = BeautifulSoup(resp.text, "html.parser")
  for link in soup.find_all("link", rel="alternate"):
    t = link.get("type", "")
    if t in ("application/rss+xml", "application/atom+xml"):
      href = link.get("href", "")
      if href:
        feed_url = urljoin(url, href)
        d = feedparser.parse(feed_url)
        return {"url": feed_url, "name": d.feed.get("title", "")}

  raise ValueError("フィードが見つかりませんでした")


def fetch_page_metadata(url: str) -> dict:
  """
  URLのページを1回取得し <title> と OGP 画像 URL を返す。
  画像は og:image、なければ twitter:image。相対パスは urljoin で絶対URL化する。
  取得失敗・例外・タイトル空文字の場合は title を URL にフォールバックし、
  image_url は None を返す（例外は送出しない）。
  戻り値: {"title": title, "image_url": image_url}
  """
  title = url
  image_url = None
  try:
    resp = requests.get(url, timeout=10, headers={"User-Agent": "starts/1.0"})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    if soup.title and soup.title.string:
      page_title = soup.title.string.strip()
      if page_title:
        title = page_title
    meta = (
      soup.find("meta", attrs={"property": "og:image"})
      or soup.find("meta", attrs={"name": "twitter:image"})
      or soup.find("meta", attrs={"property": "twitter:image"})
    )
    if meta:
      content = (meta.get("content") or "").strip()
      if content:
        image_url = urljoin(url, content)
  except Exception:
    pass
  return {"title": title, "image_url": image_url}


def fetch_page_title(url: str) -> str:
  """
  URLのページを取得し <title> を返す。
  取得失敗・例外・空文字の場合はフォールバックとして URL 自体を返す
  （例外は送出しない）。
  """
  return fetch_page_metadata(url)["title"]
