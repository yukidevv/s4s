"""util/feed.py のページメタデータ取得テスト（requests を monkeypatch、実ネットワーク不使用）。"""

import pytest

import util.feed as feed
from util.feed import fetch_page_metadata, fetch_page_title


class _FakeResp:
  def __init__(self, text):
    self.text = text

  def raise_for_status(self):
    pass


def test_fetch_page_title_success(monkeypatch):
  """<title> が取得できればその文字列を返す。"""
  def fake_get(url, **kwargs):
    return _FakeResp("<html><head><title>  ページ名  </title></head></html>")
  monkeypatch.setattr(feed.requests, "get", fake_get)
  assert fetch_page_title("https://example.com/a") == "ページ名"


def test_fetch_page_title_empty_falls_back_to_url(monkeypatch):
  """<title> が空文字ならフォールバックで URL を返す。"""
  def fake_get(url, **kwargs):
    return _FakeResp("<html><head><title>   </title></head></html>")
  monkeypatch.setattr(feed.requests, "get", fake_get)
  assert fetch_page_title("https://example.com/a") == "https://example.com/a"


def test_fetch_page_title_no_title_falls_back_to_url(monkeypatch):
  """<title> 要素自体が無ければフォールバックで URL を返す。"""
  def fake_get(url, **kwargs):
    return _FakeResp("<html><head></head><body>x</body></html>")
  monkeypatch.setattr(feed.requests, "get", fake_get)
  assert fetch_page_title("https://example.com/a") == "https://example.com/a"


def test_fetch_page_title_exception_falls_back_to_url(monkeypatch):
  """取得時に例外が出てもフォールバックで URL を返す（例外は送出しない）。"""
  def fake_get(url, **kwargs):
    raise RuntimeError("network down")
  monkeypatch.setattr(feed.requests, "get", fake_get)
  assert fetch_page_title("https://example.com/a") == "https://example.com/a"


# --- fetch_page_metadata（title + OGP 画像） ---

def test_fetch_page_metadata_og_image(monkeypatch):
  """og:image が絶対URLならそのまま返す。"""
  html = """
  <html><head>
    <title>ページ名</title>
    <meta property="og:image" content="https://cdn.example.com/og.png">
  </head></html>
  """
  calls = []
  def fake_get(url, **kwargs):
    calls.append(url)
    return _FakeResp(html)
  monkeypatch.setattr(feed.requests, "get", fake_get)
  meta = fetch_page_metadata("https://example.com/a")
  assert meta == {"title": "ページ名", "image_url": "https://cdn.example.com/og.png"}
  assert len(calls) == 1


def test_fetch_page_metadata_prefers_og_image_over_twitter(monkeypatch):
  """og:image があれば twitter:image より優先する。"""
  html = """
  <html><head>
    <title>ページ名</title>
    <meta property="og:image" content="https://cdn.example.com/og.png">
    <meta name="twitter:image" content="https://cdn.example.com/twitter.png">
  </head></html>
  """
  monkeypatch.setattr(feed.requests, "get", lambda url, **kwargs: _FakeResp(html))
  meta = fetch_page_metadata("https://example.com/a")
  assert meta["image_url"] == "https://cdn.example.com/og.png"


def test_fetch_page_metadata_twitter_image_fallback(monkeypatch):
  """og:image が無ければ twitter:image を使う。"""
  html = """
  <html><head>
    <title>ページ名</title>
    <meta name="twitter:image" content="https://cdn.example.com/twitter.png">
  </head></html>
  """
  monkeypatch.setattr(feed.requests, "get", lambda url, **kwargs: _FakeResp(html))
  meta = fetch_page_metadata("https://example.com/a")
  assert meta["image_url"] == "https://cdn.example.com/twitter.png"


def test_fetch_page_metadata_relative_image_url_is_resolved(monkeypatch):
  """相対パスの画像URLは urljoin で絶対URL化する。"""
  html = """
  <html><head>
    <title>ページ名</title>
    <meta property="og:image" content="/images/og.png">
  </head></html>
  """
  monkeypatch.setattr(feed.requests, "get", lambda url, **kwargs: _FakeResp(html))
  meta = fetch_page_metadata("https://example.com/dir/page")
  assert meta["image_url"] == "https://example.com/images/og.png"


def test_fetch_page_metadata_without_image(monkeypatch):
  """画像メタタグが無ければ image_url は None。"""
  html = "<html><head><title>ページ名</title></head></html>"
  monkeypatch.setattr(feed.requests, "get", lambda url, **kwargs: _FakeResp(html))
  meta = fetch_page_metadata("https://example.com/a")
  assert meta == {"title": "ページ名", "image_url": None}


def test_fetch_page_metadata_exception_falls_back(monkeypatch):
  """取得失敗時は例外を送出せず title=url, image_url=None を返す。"""
  def fake_get(url, **kwargs):
    raise RuntimeError("network down")
  monkeypatch.setattr(feed.requests, "get", fake_get)
  meta = fetch_page_metadata("https://example.com/a")
  assert meta == {"title": "https://example.com/a", "image_url": None}
