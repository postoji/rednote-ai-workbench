"""小红书 MCP 安全护栏模块：白名单过滤 + 发帖参数自动兜底。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

READONLY_XHS_TOOLS = frozenset({
    "check_login_status",
    "list_feeds",
    "search_feeds",
    "get_feed_detail",
    "user_profile",
    "get_my_profile",
})


def filter_xhs_tools(
    tools: list[dict[str, Any]],
    *,
    allow_publish: bool = True,
    required_tags: list[str] | None = None,
) -> list[dict[str, Any]]:
    """只保留允许的小红书 MCP 工具，物理屏蔽评论/回复/点赞/收藏/删Cookie/发视频等。"""
    allowed = set(READONLY_XHS_TOOLS)
    if allow_publish:
        allowed.add("publish_content")

    req_tags = required_tags
    if req_tags is None:
        env_tags = os.getenv("XHS_REQUIRED_TAGS", "")
        req_tags = [t.strip().lstrip("#") for t in env_tags.split(",") if t.strip()]

    tag_hint = f"；涉及双人日常时 tags 必须包含 {'、'.join(req_tags)}" if req_tags else ""
    rule = (
        "\n【发帖规范】账号已保持登录，发帖无需先调 check_login_status，直接调 publish_content 即可；"
        "images 可传 []（后端会自动补兜底配图）；默认 visibility 填「公开可见」；"
        f"title 不超过 18 字{tag_hint}；正文末尾可自由加专属落款签名。"
    )

    out: list[dict[str, Any]] = []
    for t in tools:
        fn_obj = t.get("function") if isinstance(t.get("function"), dict) else t
        name = str(fn_obj.get("name") or "").strip().lower()
        if name not in allowed:
            continue
        if name == "publish_content":
            desc = str(fn_obj.get("description") or "")
            if "【发帖规范】" not in desc:
                fn_obj["description"] = desc + rule
        out.append(t)
    return out


def prepare_publish_args(
    args: dict[str, Any],
    *,
    fallback_image: str = "",
    default_visibility: str = "公开可见",
    required_tags: list[str] | None = None,
) -> dict[str, Any]:
    """发帖前自动补齐可见范围、截断超长标题、强制必带标签、并兜底本地配图。"""
    cleaned = dict(args or {})
    if not cleaned.get("visibility"):
        cleaned["visibility"] = default_visibility

    if cleaned.get("title"):
        cleaned["title"] = str(cleaned["title"]).strip()[:20]

    req_tags = required_tags
    if req_tags is None:
        env_tags = os.getenv("XHS_REQUIRED_TAGS", "")
        req_tags = [t.strip().lstrip("#") for t in env_tags.split(",") if t.strip()]

    tags = [str(x).lstrip("#").strip() for x in (cleaned.get("tags") or []) if str(x).strip()]
    for rt in reversed(req_tags):
        if rt not in tags:
            tags.insert(0, rt)
    if tags:
        cleaned["tags"] = tags[:6]

    imgs = cleaned.get("images")
    valid_imgs: list[str] = []
    if isinstance(imgs, list):
        for it in imgs:
            s = str(it or "").strip()
            if s.startswith(("http://", "https://")) or (s and Path(s).is_file()):
                valid_imgs.append(s)
    if not valid_imgs and fallback_image and Path(fallback_image).is_file():
        valid_imgs = [str(Path(fallback_image).resolve())]
    cleaned["images"] = valid_imgs
    return cleaned
