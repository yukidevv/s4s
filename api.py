#!/usr/bin/env python3

import os
from typing import Optional
import feedparser
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel
from util.url import get_domain
from util.feed import discover_feed, fetch_page_metadata
from db.db import StartsDB

app = FastAPI()

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
  expected = os.environ.get("STARTS_TOKEN", "")
  if expected and request.url.path not in ("/sw.js", "/manifest.json", "/icon.png") and request.query_params.get("token") != expected:
    return Response("Forbidden", status_code=403)
  return await call_next(request)

class SourceRequest(BaseModel):
  url: str

class SourceRenameRequest(BaseModel):
  url: str
  name: str

class BookmarkRequest(BaseModel):
  url: str

class BookmarkUpdateRequest(BaseModel):
  title: Optional[str] = None
  memo: Optional[str] = None

class PushSubscriptionRequest(BaseModel):
  endpoint: str
  p256dh: str
  auth: str


@app.get("/api/entries")
def list_entries():
  db = StartsDB()
  return db.fetch_entries()


@app.post("/api/entries/read-all")
def mark_all_read():
  db = StartsDB()
  return {"updated": db.mark_all_read()}


@app.delete("/api/entries/{entry_id}")
def delete_entry(entry_id: str):
  db = StartsDB()
  if not db.delete_entry(entry_id):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"deleted": entry_id}


@app.get("/api/sources")
def list_sources():
  db = StartsDB()
  return db.get_sources()


@app.post("/api/sources", status_code=201)
def add_source(body: SourceRequest):
  db = StartsDB()
  if not get_domain(body.url):
    raise HTTPException(status_code=400, detail="無効なURLです")
  try:
    feed = discover_feed(body.url)
  except ValueError as e:
    raise HTTPException(status_code=400, detail=str(e))
  domain = get_domain(feed["url"])
  name = feed["name"] or domain
  db.add_source(feed["url"], domain, name)

  existing_hashes = db.fetch_all()
  d = feedparser.parse(feed["url"])
  for entry in d.entries:
    content_hash = db._hash(entry.link)
    if content_hash in existing_hashes:
      break
    db.register_feed(entry.title, entry.link, domain, name)
    existing_hashes.add(content_hash)

  return {"url": feed["url"], "domain": domain, "name": name}


@app.patch("/api/sources")
def rename_source(body: SourceRenameRequest):
  db = StartsDB()
  name = body.name.strip()
  if not name:
    raise HTTPException(status_code=400, detail="名前を入力してください")
  if not db.rename_source(body.url, name):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"url": body.url, "name": name}


@app.delete("/api/sources")
def delete_source(body: SourceRequest):
  db = StartsDB()
  if not db.delete_source(body.url):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"deleted": body.url}


@app.post("/api/entries/{entry_id}/save", status_code=200)
def save_entry(entry_id: str):
  db = StartsDB()
  feed = db.get_feed(entry_id)
  if feed is None:
    raise HTTPException(status_code=404, detail="見つかりません")
  meta = fetch_page_metadata(feed["link"])
  fetched_title = (meta.get("title") or "").strip()
  # 取得失敗時は fetch_page_metadata が URL を返すので、その場合はフィードのタイトルを使う
  if fetched_title and fetched_title != feed["link"]:
    title = fetched_title
  else:
    title = feed.get("title") or feed["link"]
  domain = feed.get("domain") or get_domain(feed["link"])
  bookmark = db.add_bookmark(title, feed["link"], domain, image_url=meta.get("image_url"))
  # 新着一覧から消す（フィードの重複検知用にレコード自体は残すソフト削除）
  db.delete_entry(entry_id)
  return bookmark


@app.get("/api/bookmarks")
def list_bookmarks():
  db = StartsDB()
  return db.fetch_bookmarks()


@app.post("/api/bookmarks", status_code=201)
def add_bookmark(body: BookmarkRequest):
  db = StartsDB()
  domain = get_domain(body.url)
  if not domain:
    raise HTTPException(status_code=400, detail="無効なURLです")
  meta = fetch_page_metadata(body.url)
  title = meta.get("title") or body.url
  return db.add_bookmark(title, body.url, domain, image_url=meta.get("image_url"))


@app.patch("/api/bookmarks/{entry_id}")
def update_bookmark(entry_id: str, body: BookmarkUpdateRequest):
  db = StartsDB()
  title = body.title
  if title is not None:
    title = title.strip()
    if not title:
      raise HTTPException(status_code=400, detail="タイトルを入力してください")
  if not db.update_bookmark(entry_id, title=title, memo=body.memo):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"id": entry_id, "title": title, "memo": body.memo}


@app.delete("/api/bookmarks/{entry_id}")
def delete_bookmark(entry_id: str):
  db = StartsDB()
  if not db.delete_bookmark(entry_id):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"deleted": entry_id}


@app.get("/manifest.json")
def get_manifest(token: str = Query(""), base: str = Query("")):
  start_url = f"{base}/?token={token}" if token else f"{base}/"
  return JSONResponse({
    "name": "s4s",
    "short_name": "s4s",
    "description": "RSSリーダー・ブックマーク管理",
    "start_url": start_url,
    "display": "standalone",
    "background_color": "#f5f5f5",
    "theme_color": "#5865f2",
    "icons": [{"src": "icon.png", "sizes": "any", "type": "image/png", "purpose": "any maskable"}]
  })


@app.get("/sw.js")
def service_worker():
  return FileResponse("static/sw.js", media_type="text/javascript")


@app.get("/api/vapid-public-key")
def get_vapid_public_key():
  key = os.environ.get("VAPID_PUBLIC_KEY", "")
  if not key:
    raise HTTPException(status_code=503, detail="VAPID keys not configured")
  return {"publicKey": key}


@app.post("/api/push/subscribe", status_code=201)
def subscribe_push(body: PushSubscriptionRequest):
  db = StartsDB()
  db.add_push_subscription(body.endpoint, body.p256dh, body.auth)
  return {"subscribed": True}


@app.delete("/api/push/subscribe")
def unsubscribe_push(body: PushSubscriptionRequest):
  db = StartsDB()
  db.delete_push_subscription(body.endpoint)
  return {"unsubscribed": True}


app.mount("/", StaticFiles(directory="static", html=True), name="static")
