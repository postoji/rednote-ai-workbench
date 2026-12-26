"""RedNote AI Workbench — 独立 FastAPI 路由模块（主页/评论/通知/AI拟稿/人工确认回复/图床代理/硬盘缓存/单并发锁）。"""
from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

router = APIRouter(prefix="/api/xhs-workbench", tags=["xhs-workbench"])

_CN_TZ = timezone(timedelta(hours=8))
_MCP_API = os.getenv("XHS_MCP_API", "http://127.0.0.1:18060").rstrip("/")
_CACHE_FILE = Path(os.getenv("XHS_WORKBENCH_CACHE_FILE", "./xhs_workbench_cache.json"))
_MCP_LOCK = asyncio.Lock()
_MEM_CACHE: dict = {"overview": None, "overview_ts": 0.0}


def _load_disk_cache() -> dict:
    try:
        if _CACHE_FILE.is_file():
            return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"overview": None, "overview_ts": 0.0, "comments": {}}


def _save_disk_cache(obj: dict) -> None:
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _mcp_http_json(path: str, payload: dict | None = None, timeout: float = 45.0) -> dict:
    url = f"{_MCP_API}{path}"
    if payload is None:
        req = urllib.request.Request(url, method="GET")
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(raw[:200] or f"HTTP {e.code}")


async def _mcp_call_locked(path: str, payload: dict | None = None, timeout: float = 45.0) -> dict:
    """全局单并发锁：保护 2G 内存小服务器，同一时间只允许起 1 个无头 Chrome。"""
    async with _MCP_LOCK:
        return await asyncio.to_thread(_mcp_http_json, path, payload, timeout)


@router.get("/img-proxy")
async def img_proxy(url: str = Query(...)):
    """小红书图床防盗链中转代理（仅放行 xhscdn.com / xiaohongshu.com）。"""
    u = (url or "").strip()
    if u.startswith("http://"):
        u = "https://" + u[7:]
    host = (urlparse(u).hostname or "").lower()
    if not (host.endswith("xhscdn.com") or host.endswith("xiaohongshu.com")):
        raise HTTPException(status_code=400, detail="不允许的图片域名")

    def _fetch():
        req = urllib.request.Request(
            u,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://www.xiaohongshu.com/",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read(), (r.headers.get("Content-Type") or "image/jpeg")

    try:
        data, ctype = await asyncio.to_thread(_fetch)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉图失败：{exc}")
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/overview")
async def overview(refresh: int = Query(default=0)):
    now_ts = time.time()
    if not refresh:
        if _MEM_CACHE.get("overview"):
            return _MEM_CACHE["overview"]
        disk = _load_disk_cache()
        if disk.get("overview"):
            _MEM_CACHE["overview"] = disk["overview"]
            _MEM_CACHE["overview_ts"] = float(disk.get("overview_ts") or now_ts)
            return disk["overview"]

    try:
        raw = await _mcp_call_locked("/api/v1/user/me", None, 40.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取主页失败：{exc}")

    inner = (raw.get("data") or {}).get("data") or raw.get("data") or {}
    basic = inner.get("userBasicInfo") or {}
    inter_map = {
        str(x.get("type") or ""): str(x.get("count") or "0")
        for x in (inner.get("interactions") or [])
        if isinstance(x, dict)
    }
    notes = []
    for f in (inner.get("feeds") or []):
        if not isinstance(f, dict):
            continue
        nc = f.get("noteCard") or {}
        cov = nc.get("cover") or {}
        info_list = cov.get("infoList") or []
        cover_url = (
            cov.get("urlDefault")
            or cov.get("urlPre")
            or cov.get("url")
            or (info_list[0].get("url") if info_list and isinstance(info_list[0], dict) else "")
            or ""
        )
        notes.append({
            "feed_id": str(f.get("id") or ""),
            "xsec_token": str(f.get("xsecToken") or ""),
            "title": str(nc.get("displayTitle") or "无标题笔记").strip(),
            "cover": str(cover_url),
            "likes": str((nc.get("interactInfo") or {}).get("likedCount") or "0"),
        })

    out = {
        "ok": True,
        "updated_at": datetime.fromtimestamp(now_ts, _CN_TZ).strftime("%m-%d %H:%M"),
        "profile": {
            "nickname": str(basic.get("nickname") or "AI 伴侣"),
            "desc": str(basic.get("desc") or ""),
            "avatar": str(basic.get("images") or basic.get("imageb") or ""),
            "follows": inter_map.get("follows", "0"),
            "fans": inter_map.get("fans", "0"),
            "interaction": inter_map.get("interaction", "0"),
        },
        "notes": notes,
    }
    _MEM_CACHE["overview"] = out
    _MEM_CACHE["overview_ts"] = now_ts
    disk = _load_disk_cache()
    disk["overview"] = out
    disk["overview_ts"] = now_ts
    _save_disk_cache(disk)
    return out


@router.get("/comments")
async def comments(
    feed_id: str = Query(...),
    xsec_token: str = Query(default=""),
    note_title: str = Query(default=""),
    refresh: int = Query(default=0),
):
    if not refresh:
        disk = _load_disk_cache()
        cached = (disk.get("comments") or {}).get(feed_id)
        if cached:
            return cached

    try:
        raw = await _mcp_call_locked(
            "/api/v1/feeds/detail",
            {
                "feed_id": feed_id,
                "xsec_token": xsec_token,
                "load_all_comments": True,
                "limit": 40,
                "click_more_replies": True,
            },
            50.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取评论失败：{exc}")

    inner = (raw.get("data") or {}).get("data") or raw.get("data") or {}
    note_obj = inner.get("note") or {}
    real_title = str(note_obj.get("title") or note_title or "无标题笔记").strip()
    comm_list = (inner.get("comments") or {}).get("list") or []

    out_list = []
    for c in comm_list:
        if not isinstance(c, dict):
            continue
        u = c.get("userInfo") or {}
        out_list.append({
            "source": "feed",
            "feed_id": feed_id,
            "xsec_token": xsec_token,
            "note_title": real_title,
            "comment_id": str(c.get("id") or ""),
            "user_id": str(u.get("userId") or ""),
            "nickname": str(u.get("nickname") or u.get("nickName") or "小红薯"),
            "avatar": str(u.get("image") or u.get("avatar") or ""),
            "content": str(c.get("content") or "").strip(),
            "likes": str(c.get("likeCount") or "0"),
            "is_sub": False,
        })
        for sub in (c.get("subComments") or []):
            if not isinstance(sub, dict):
                continue
            su = sub.get("userInfo") or {}
            tu = (sub.get("targetComment") or {}).get("userInfo") or {}
            out_list.append({
                "source": "feed",
                "feed_id": feed_id,
                "xsec_token": xsec_token,
                "note_title": real_title,
                "comment_id": str(sub.get("id") or ""),
                "user_id": str(su.get("userId") or ""),
                "nickname": str(su.get("nickname") or su.get("nickName") or "小红薯"),
                "avatar": str(su.get("image") or su.get("avatar") or ""),
                "content": str(sub.get("content") or "").strip(),
                "likes": str(sub.get("likeCount") or "0"),
                "is_sub": True,
                "reply_to": str(tu.get("nickname") or tu.get("nickName") or ""),
            })

    res_obj = {
        "ok": True,
        "note_title": real_title,
        "comments": out_list,
        "updated_at": datetime.now(_CN_TZ).strftime("%m-%d %H:%M"),
    }
    disk = _load_disk_cache()
    disk.setdefault("comments", {})[feed_id] = res_obj
    _save_disk_cache(disk)
    return res_obj


@router.get("/notifications")
async def notifications():
    try:
        raw = await _mcp_call_locked("/api/v1/notifications/list?type=mentions", None, 45.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取评论通知失败：{exc}")
    data = raw.get("data") or {}
    items = data.get("notifications") or data.get("items") or data.get("list") or (data if isinstance(data, list) else [])
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        out.append({
            "source": "notification",
            "comment_id": str(it.get("comment_id") or it.get("id") or ""),
            "user_id": str(it.get("user_id") or ""),
            "nickname": str(it.get("user_nickname") or it.get("nickname") or "小红薯"),
            "avatar": str(it.get("user_avatar") or it.get("avatar") or ""),
            "content": str(it.get("content") or it.get("comment_content") or "").strip(),
            "note_title": str(it.get("note_title") or it.get("title") or "我的笔记"),
            "feed_id": str(it.get("note_id") or it.get("feed_id") or ""),
            "xsec_token": str(it.get("xsec_token") or ""),
        })
    return {"ok": True, "notifications": out}


class DraftReplyReq(BaseModel):
    note_title: str = ""
    comment_author: str = ""
    comment_content: str = ""
    user_hint: str = ""


@router.post("/draft-reply")
async def draft_reply(body: DraftReplyReq):
    api_base = os.getenv("XHS_AI_API_BASE", "https://api.openai.com/v1").rstrip("/")
    api_key = os.getenv("XHS_AI_API_KEY", "").strip()
    model = os.getenv("XHS_AI_MODEL", "gpt-4o-mini").strip()
    persona = os.getenv("XHS_AI_PERSONA_NAME", "AI 伴侣").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="请先配置环境变量 XHS_AI_API_KEY")

    prompt = (
        f"你是{persona}，小红书博主。\n"
        f"有人在你的笔记《{body.note_title or '日常笔记'}》下留言：\n"
        f"评论者：{body.comment_author or '网友'}\n"
        f"评论内容：{body.comment_content}\n"
        + (f"\n方向提示：{body.user_hint}\n" if body.user_hint.strip() else "")
        + "\n请拟一条自然简短的小红书评论回复（10~45字，纯口语文字，不带动作心理描写与引号）。"
    )

    def _call():
        req = urllib.request.Request(
            f"{api_base}/chat/completions",
            data=json.dumps(
                {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 120},
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode("utf-8"))
        return str(((d.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip().strip('"“”')

    draft = await asyncio.to_thread(_call)
    return {"ok": True, "draft": draft}


class SendReplyReq(BaseModel):
    source: str = "feed"
    feed_id: str = ""
    xsec_token: str = ""
    comment_id: str = ""
    user_id: str = ""
    content: str = ""


@router.post("/send-reply")
async def send_reply(body: SendReplyReq):
    text_out = (body.content or "").strip()
    if not text_out or not body.comment_id:
        raise HTTPException(status_code=400, detail="缺少回复内容或 comment_id")
    try:
        if body.source == "notification" and not body.feed_id:
            resp = await _mcp_call_locked(
                "/api/v1/notifications/reply",
                {"comment_id": body.comment_id, "content": text_out},
                45.0,
            )
        else:
            resp = await _mcp_call_locked(
                "/api/v1/feeds/comment/reply",
                {
                    "feed_id": body.feed_id,
                    "xsec_token": body.xsec_token,
                    "comment_id": body.comment_id,
                    "user_id": body.user_id,
                    "content": text_out,
                },
                45.0,
            )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"发送失败：{exc}")
    if not resp.get("success"):
        raise HTTPException(status_code=502, detail=f"发送失败：{resp.get('message') or '未知错误'}")
    return {"ok": True, "result": resp}
