"""小红书视频笔记自动抽帧看片器（ffmpeg 抽 4 帧拼 2x2 连环画 + OpenAI 兼容多模态视觉模型）。"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path


def _find_ffmpeg() -> str:
    p = shutil.which("ffmpeg")
    if p:
        return p
    pw_root = Path.home() / ".cache" / "ms-playwright"
    if pw_root.is_dir():
        for cand in sorted(pw_root.glob("ffmpeg-*/ffmpeg-linux*"), reverse=True):
            if cand.is_file():
                return str(cand)
    return ""


def _pick_video_url_and_duration(note_obj: dict) -> tuple[str, int]:
    if not isinstance(note_obj, dict):
        return "", 0
    vid = note_obj.get("video")
    if not isinstance(vid, dict):
        return "", 0
    duration = int(
        (vid.get("capa") or {}).get("duration")
        or (vid.get("media") or {}).get("video", {}).get("duration")
        or 0
    )
    stream = (vid.get("media") or {}).get("stream") or {}
    if not isinstance(stream, dict):
        return "", duration

    candidates: list[tuple[int, int, str]] = []
    for codec, items in stream.items():
        if not isinstance(items, list):
            continue
        pref = 0 if str(codec).lower() in ("h264", "avc") else 1
        for it in items:
            if not isinstance(it, dict):
                continue
            url = str(it.get("masterUrl") or "").strip()
            if not url:
                baks = it.get("backupUrls") or []
                url = str(baks[0]).strip() if baks else ""
            if not url:
                continue
            size = int(it.get("size") or 999999999)
            candidates.append((pref, size, url))

    if not candidates:
        return "", duration
    candidates.sort(key=lambda x: (x[0], x[1]))
    url = candidates[0][2]
    if url.startswith("http://"):
        url = "https://" + url[7:]
    return url, duration


def _download_and_make_storyboard_b64(video_url: str, duration: int) -> str:
    ffmpeg_bin = _find_ffmpeg()
    if not ffmpeg_bin or not video_url:
        return ""

    tmpdir = tempfile.mkdtemp(prefix="xhs_vid_")
    vid_path = os.path.join(tmpdir, "v.mp4")
    try:
        req = urllib.request.Request(
            video_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://www.xiaohongshu.com/",
            },
        )
        max_bytes = 18 * 1024 * 1024
        got = 0
        with urllib.request.urlopen(req, timeout=18) as resp, open(vid_path, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if got >= max_bytes:
                    break
        if got < 4096:
            return ""

        dur = max(4, duration or 12)
        timestamps = [round(dur * r, 2) for r in (0.12, 0.38, 0.65, 0.88)]
        frames = []
        from PIL import Image

        for idx, ts in enumerate(timestamps):
            out_jpg = os.path.join(tmpdir, f"f{idx}.jpg")
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-ss", str(ts), "-i", vid_path,
                    "-vframes", "1", "-vf", "scale=360:-2", "-q:v", "4", out_jpg,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if os.path.isfile(out_jpg) and os.path.getsize(out_jpg) > 1000:
                frames.append(Image.open(out_jpg).convert("RGB"))

        if not frames:
            return ""
        while len(frames) < 4:
            frames.append(frames[-1].copy())

        fw = 360
        fh = min(480, max(200, int(frames[0].height * (fw / max(1, frames[0].width)))))
        grid = Image.new("RGB", (fw * 2, fh * 2), (18, 18, 18))
        for im, pos in zip(frames[:4], [(0, 0), (fw, 0), (0, fh), (fw, fh)]):
            grid.paste(im.resize((fw, fh), Image.Resampling.LANCZOS), pos)

        buf = io.BytesIO()
        grid.save(buf, format="JPEG", quality=80)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _call_openai_vision(prompt: str, b64_jpeg: str) -> str:
    api_base = os.getenv("XHS_AI_API_BASE", "https://api.openai.com/v1").rstrip("/")
    api_key = os.getenv("XHS_AI_API_KEY", "").strip()
    model = os.getenv("XHS_AI_MODEL", "gpt-4o-mini").strip()
    if not api_key:
        return ""

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"}},
                ],
            }
        ],
        "max_tokens": 300,
    }
    req = urllib.request.Request(
        f"{api_base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


async def watch_xhs_video_note(note_obj: dict, title: str = "", desc: str = "") -> str:
    """下载小红书视频抽 4 帧拼 2x2 连环画，用多模态模型总结画面实况。"""
    video_url, duration = _pick_video_url_and_duration(note_obj)
    if not video_url:
        return ""

    b64_img = await asyncio.to_thread(_download_and_make_storyboard_b64, video_url, duration)
    if not b64_img:
        return ""

    prompt = (
        "这是一条小红书短视频按时间顺序抽取的 4 帧关键画面（左上→右上→左下→右下）。\n"
        f"视频标题：{title or note_obj.get('title') or '无标题'}\n"
        f"视频文案：{str(desc or note_obj.get('desc') or '')[:200]}\n"
        "请用 80~160 字客观生动地描述这条视频从头到尾拍了什么（主体、动作变化、表情氛围、画面字幕文字），"
        "让没有看到原视频的人立刻像亲眼看完这条短视频一样。"
    )
    try:
        summary = await asyncio.to_thread(_call_openai_vision, prompt, b64_img)
    except Exception:
        return ""
    if not summary:
        return ""
    dur_label = f"{duration}秒" if duration else "短视频"
    return f"【视频画面实况（已抽帧看完，时长 {dur_label}）】\n{summary}"


def parse_note_from_mcp_text(text: str) -> dict | None:
    """从 xiaohongshu-mcp get_feed_detail 返回文本中解析 note JSON。"""
    if not text or '"video"' not in text:
        return None
    try:
        obj = json.loads(text)
    except Exception:
        return None
    if isinstance(obj, dict):
        if isinstance(obj.get("note"), dict):
            return obj["note"]
        data = obj.get("data")
        if isinstance(data, dict):
            if isinstance(data.get("note"), dict):
                return data["note"]
            inner = data.get("data")
            if isinstance(inner, dict) and isinstance(inner.get("note"), dict):
                return inner["note"]
    return None
