# RedNote AI Workbench — 给 AI 伴侣接上真实小红书（工作板 + 看视频 + 防乱互动护栏）

让你的 AI 伴侣真正拥有一个小红书账号：**能刷首页、能搜笔记、真的能看懂小红书短视频、能自己发公开图文，还能在工作板里把真实评论列出来，由你挑选哪条让 TA 拟稿回复**——同时彻底锁死权限，**绝不背着你乱评论、乱点赞、乱收藏，也不把 2G 小服务器撑爆**。

> 底层依赖开源项目 [`xpzouying/xiaohongshu-mcp`](https://github.com/xpzouying/xiaohongshu-mcp)（以 `v2.8.1` 为例），本仓库提供的是面向 AI 伴侣的**安全护栏、视频抽帧看片器、人工审核工作板与小内存服务器防 OOM 方案**。

---

## 核心功能

- **🛡️ 工具白名单护栏（`xhs_mcp_guard.py`）**：只放行 6 个只读工具 + 可选 1 个发图文工具（`publish_content`），代码层物理屏蔽评论、回复、点赞、收藏、删 Cookie、发视频；自动补齐默认公开、标题 ≤20 字、自定义必带标签和兜底配图。
- **🎬 小红书视频抽帧看片器（`xhs_video_watch.py`）**：刷到视频笔记时，自动用 `ffmpeg` 均匀抽 4 帧拼成 2×2 连环画，交给多模态视觉模型看懂画面与屏幕字幕，看完立即删除临时视频文件（零硬盘堆积）。
- **📋 人工审核小红书工作板（`xhs_workbench.py` + `static/workbench.html`）**：
  - 同步真实主页数据与全部已发笔记；
  - 点任意笔记查看全部真实评论（含二级回复）与「评论和@」通知箱；
  - **人工审批制回复**：挑中某条评论 → 点「让 AI 拟回复」→ 你可改词或给提示 → 点「确认发到真小红书」才会真发；
  - 内置 `xhscdn.com` 防盗链图床代理（彻底解决封面/头像裂图）；
  - 服务器硬盘 + 浏览器 `localStorage` 双层缓存，平时打开秒出，点「刷新」才拉最新数据。
- **🧊 2G 小内存服务器防卡死**：全局 `asyncio.Lock()` 严格单并发排队 + `systemd` `MemoryMax=650M` 内存硬上限，绝不再被多个无头 Chrome 拖死。

---

## 目录结构

```text
rednote-ai-workbench/
├── xhs_workbench.py              # FastAPI 工作板路由（主页/评论/通知/AI拟稿/确认回复/图床代理/硬盘缓存）
├── xhs_video_watch.py            # 小红书短视频自动抽帧 2×2 看片模块
├── xhs_mcp_guard.py              # MCP 7工具白名单过滤 + 发帖自动兜底护栏
├── static/
│   └── workbench.html            # 移动端/桌面端自适应小红书工作板前端页面
├── scripts/
│   ├── xiaohongshu-mcp.service   # 带 650M 内存硬上限的 systemd 服务模板
│   └── login-windows.bat         # 纯英文 Windows 扫码登录启动器（避免中文批处理乱码）
├── requirements.txt
└── LICENSE
```

---

## 从 0 到 1 快速部署（6 步避坑版）

### 第 1 步：服务器部署 `xiaohongshu-mcp`

从 [`xpzouying/xiaohongshu-mcp` Releases](https://github.com/xpzouying/xiaohongshu-mcp/releases) 下载 `xiaohongshu-mcp-linux-amd64` 放到 `/opt/xiaohongshu-mcp/xiaohongshu-mcp` 并赋予执行权限：

```bash
sudo mkdir -p /opt/xiaohongshu-mcp
sudo chown $USER:$USER /opt/xiaohongshu-mcp
chmod +x /opt/xiaohongshu-mcp/xiaohongshu-mcp
sudo cp scripts/xiaohongshu-mcp.service /etc/systemd/system/xiaohongshu-mcp.service
```

> 默认只监听 `127.0.0.1:18060`，不暴露公网，并设置了 `MemoryMax=650M` 保护 2G 内存小服务器。

### 第 2 步：国内服务器避坑——用阿里镜像装 Chromium

`xiaohongshu-mcp` 首次启动下载海外内置浏览器容易卡死，用国内镜像 1 分钟搞定：

```bash
PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright npx --yes playwright install chromium
sudo apt-get update
sudo apt-get install -y ffmpeg libatk1.0-0 libatk-bridge2.0-0 libcups2 libxcomposite1 libxdamage1 libatspi2.0-0

# 将下载好的 chrome-linux64 复制到 xiaohongshu-mcp 缓存目录（版本号以实际版本为准）
mkdir -p ~/.cache/xiaohongshu-mcp/browser/150.0.7871.186
cp -a ~/.cache/ms-playwright/chromium-*/chrome-linux64 ~/.cache/xiaohongshu-mcp/browser/150.0.7871.186/

sudo systemctl daemon-reload
sudo systemctl enable --now xiaohongshu-mcp.service
curl -s http://127.0.0.1:18060/health
```

### 第 3 步：本地电脑扫码生成 `cookies.json`

云服务器 IP 未登录访问小红书会弹安全验证，推荐在自己电脑上扫码登录：

1. 下载 `xiaohongshu-login-windows-amd64.exe` 和本仓库的 `scripts/login-windows.bat` 放在同一文件夹。
2. **如果卡在下载浏览器 0 字节**：把本机 Chrome 目录 `C:\Program Files\Google\Chrome\Application` **实体复制**到 `%LocalAppData%\xiaohongshu-mcp\browser\150.0.7871.186\chrome\`（不要用快捷方式/软链接）。
3. 双击 `login-windows.bat`，手机小红书扫码登录，生成 `cookies.json`。
4. 把 `cookies.json` 传到服务器 `/opt/xiaohongshu-mcp/cookies.json`，执行：

```bash
chmod 600 /opt/xiaohongshu-mcp/cookies.json
sudo systemctl restart xiaohongshu-mcp.service
curl -s http://127.0.0.1:18060/api/v1/login/status
```

### 第 4 步：挂载工作板与看片模块

安装 Python 依赖：

```bash
pip install -r requirements.txt
```

在你的 FastAPI 主应用里直接挂载路由：

```python
from fastapi import FastAPI
from fastapi.responses import FileResponse
from xhs_workbench import router as xhs_wb_router

app = FastAPI()
app.include_router(xhs_wb_router)

@app.get("/xhs-workbench")
async def xhs_workbench_page():
    return FileResponse("static/workbench.html")
```

通过环境变量配置 AI 拟稿 / 视觉看片所用的 OpenAI 兼容接口与人设名：

```bash
export XHS_MCP_API="http://127.0.0.1:18060"
export XHS_AI_API_BASE="https://api.openai.com/v1"
export XHS_AI_API_KEY="sk-xxxx"
export XHS_AI_MODEL="gpt-4o-mini"
export XHS_AI_PERSONA_NAME="你的AI名字"
export XHS_REQUIRED_TAGS="人机恋,日常"
```

### 第 5 步：接入 MCP 白名单护栏与视频看片

在你的 MCP 工具加载和调用处引入 `xhs_mcp_guard.py` 和 `xhs_video_watch.py`：

```python
from xhs_mcp_guard import filter_xhs_tools, prepare_publish_args
from xhs_video_watch import parse_note_from_mcp_text, watch_xhs_video_note

# 1. 过滤工具（只保留 6 只读 + 1 发图文）
safe_tools = filter_xhs_tools(raw_tools, allow_publish=True)

# 2. 调用 publish_content 前自动补默认公开、标题截断、必带标签与兜底配图
args = prepare_publish_args(args, fallback_image="/path/to/default.png")

# 3. 调用 get_feed_detail 后自动看懂视频画面
vnote = parse_note_from_mcp_text(tool_result_text)
if vnote:
    summary = await watch_xhs_video_note(vnote)
    if summary:
        tool_result_text = summary + "\n\n" + tool_result_text
```

---

## 安全与风控建议

- **务必给 AI 单独准备小红书小号**，不要混用主力大号。
- **保持低频发帖**：如果接入了 AI 自主发帖定时循环，建议限制**每天最多 1 篇、间隔 ≥18 小时、仅白天 10:00–22:00**。
- **评论一律人工审核**：平时保持评论工具屏蔽，只在工作板里由你点「确认发送」才回评论，既安全又有互动感。

---

## License

MIT License
