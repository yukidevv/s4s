#!/usr/bin/env python3

import os
from typing import Optional
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from util.url import get_domain
from util.feed import fetch_page_metadata
from db.db import StartsDB

app = FastAPI()

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
  expected = os.environ.get("STARTS_TOKEN", "")
  if expected and request.url.path not in ("/manifest.json", "/icon.png") and request.query_params.get("token") != expected:
    return Response("Forbidden", status_code=403)
  return await call_next(request)

class BookmarkRequest(BaseModel):
  url: str
  tags: Optional[list[str]] = None

class BookmarkUpdateRequest(BaseModel):
  title: Optional[str] = None
  memo: Optional[str] = None
  tags: Optional[list[str]] = None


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
  return db.add_bookmark(title, body.url, domain, image_url=meta.get("image_url"), tags=body.tags)


@app.patch("/api/bookmarks/{entry_id}")
def update_bookmark(entry_id: str, body: BookmarkUpdateRequest):
  db = StartsDB()
  title = body.title
  if title is not None:
    title = title.strip()
    if not title:
      raise HTTPException(status_code=400, detail="タイトルを入力してください")
  if not db.update_bookmark(entry_id, title=title, memo=body.memo, tags=body.tags):
    raise HTTPException(status_code=404, detail="見つかりません")
  return {"id": entry_id, "title": title, "memo": body.memo, "tags": db.fetch_tags(entry_id)}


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
    "name": "stash",
    "short_name": "stash",
    "description": "ブックマーク管理",
    "start_url": start_url,
    "display": "standalone",
    "background_color": "#f5f5f5",
    "theme_color": "#5865f2",
    "icons": [{"src": "icon.png", "sizes": "any", "type": "image/png", "purpose": "any maskable"}]
  })


app.mount("/", StaticFiles(directory="static", html=True), name="static")
