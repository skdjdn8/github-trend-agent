# 快速开始：本地自托管（3 分钟跑起来）

本指南面向**想用它、不是想开发它**的人。全程在自己电脑上运行，密钥只存在你本地的 `.env` 里（已被 gitignore，不会提交、不会上传到任何服务器）。

## 一、你需要什么

1. **Docker**（推荐）——或 Python 3.10+ + Node 18+；
2. 三个密钥（**都可选**，缺了会自动降级，见下文）：
   - `GH_TOKEN`：真实 GitHub 扫描用；
   - `LLM_API_KEY`：AI 深判用；
   - `ADMIN_API_KEY`：写操作（扫描/反馈）用。

## 二、三步跑起来

```bash
# 1) 下载项目
git clone https://github.com/skdjdn8/github-trend-agent.git
cd github-trend-agent

# 2) 填密钥：复制模板为 .env，然后用编辑器填入你的值
cp .env.example .env
#    （Windows 可用记事本打开 .env 编辑；Linux/Mac 用 nano .env）

# 3) 启动
docker compose up --build -d
```

打开浏览器访问 **http://localhost:8080**，点顶部「🔑」填入你的 `ADMIN_API_KEY`，再点「扫描数据」即可。

## 三、没有 key 也能跑（关键）

| 你填了什么 | 效果 |
|---|---|
| 什么都不填 | 能看界面，但**点「扫描」会被拒绝**（写操作需要 `ADMIN_API_KEY`） |
| 填了 `ADMIN_API_KEY` | 「扫描」和「反馈」可用；未填 `GH_TOKEN` 时跑**离线演示数据**（fixture + mock） |
| 再填 `GH_TOKEN` | 「扫描」变成**真实 GitHub 扫描**，榜单是真实热门项目 |
| 再填 `LLM_API_KEY` | 「值得关注」栏有 **AI 深判**（否则回退为按热度排序） |

所以你可以**先零配置跑起来看界面**，再逐步补 key 升级成真实工具。

## 四、三个 key 从哪申请

### 1. GH_TOKEN（真实扫描）
GitHub → 右上角头像 → **Settings** → 左侧最底 **Developer settings** → **Personal access tokens** → **Tokens (classic)** → **Generate new token (classic)** → 勾选 **`public_repo`**（读公开数据够用）→ 生成后复制 `ghp_...`。

### 2. LLM_API_KEY（AI 深判）
- **DeepSeek**（便宜，推荐）：platform.deepseek.com → 注册 → API Keys → 创建，得到 `sk-...`。
- 或 **OpenAI**：platform.openai.com → API Keys。
- 用 DeepSeek 时，`.env` 里保持默认的 `LLM_API_BASE=https://api.deepseek.com/v1` 即可；换 OpenAI 就把 base 改成 `https://api.openai.com/v1`。

### 3. ADMIN_API_KEY（写操作密钥）
随便生成一长串即可：
```bash
openssl rand -hex 24        # Linux/Mac
```
Windows 没有 openssl 的话，直接手打一串 30 位以上的随机字符也行。

> 注意：`.env.example` 里的 `change-me-to-a-long-random-string` 是**占位值**，不改成自己的随机串时写操作会被后端拒绝（503），避免"所有人都知道密钥"。

## 五、定时自动更新（可选）

想让项目每天自动扫一次，就不用每天手动点「扫描」：

- **Windows**：项目里带了 `windows_scheduler_register.ps1`，注册后每天 09:00、周日 10:00 自动跑。
- **Linux/Mac**：用 cron：
  ```bash
  crontab -e
  # 每天 09:00 跑真实扫描
  0 9 * * * cd ~/github-trend-agent && docker compose exec backend python main.py --top-n 20 --config llm_providers.json >> logs/cron.log 2>&1
  ```

## 六、推送通知（可选，让"助手主动发给你"）

想让项目每天跑完**自动把摘要推到你的微信**（而不是打开网页看），配一个通知渠道即可：

- **Server酱**（推荐）：[sct.ftqq.com](https://sct.ftqq.com) 注册拿 `SendKey`，然后在 `.env` 里填：
  ```
  NOTIFY_CHANNEL=serverchan
  SERVERCHAN_SEND_KEY=SCTxxxxxxxx
  ```
- **PushPlus**：[www.pushplus.plus](https://www.pushplus.plus) 注册拿 `token`，然后：
  ```
  NOTIFY_CHANNEL=pushplus
  PUSHPLUS_TOKEN=xxxxxxxx
  ```

配置后，配合上面的「定时自动更新」，每天 09:00 扫描完就会收到一条微信推送，内容是当天「值得关注 + 新热点」的摘要。

> 凭证同样只在你本地 `.env` 里，不进仓库、不上服务器。

## 七、常见问题

**Q：`docker compose up` 报端口被占用？**
把 `docker-compose.yml` 里 `frontend` 的 `8080:80` 改成别的端口（如 `8090:80`）。

**Q：点「扫描」提示 401？**
说明 `ADMIN_API_KEY` 没配对。检查 `.env` 里的值和网页顶部 🔑 输入的是否一致。

**Q：点「扫描」提示 503？**
后端没读到 `ADMIN_API_KEY`，或仍是 `.env.example` 的占位值。检查 `.env` 并重启容器（`docker compose up -d`）。访问 `http://localhost:8000/healthz` 看 `auth_configured` 是否为 `true`（Docker 环境经 `http://localhost:8080/healthz`）。

**Q：我明明没输入密钥，为什么还能扫描？**
浏览器会把填过一次的密钥存在本地（localStorage）。若顶部显示「🔑 已保存」，说明用的是上次存的密钥；点「清除」即可删掉。若密钥已清除仍能扫描，说明你连的是旧版后端进程——重启后端，并用 `GET /healthz` 的 `auth_configured` + `uptime_seconds` 确认跑的是最新代码。

**Q：扫描完还是演示数据？**
顶部徽标显示「演示数据」说明 `GH_TOKEN` 没被读到。确认 `.env` 里 `GH_TOKEN=ghp_...` 没有空格、且 `docker compose up -d` 已重新启动生效。

**Q：想看真实数据但不想装 Docker？**
可以不依赖 Docker，用 Python + Node 直接跑：
```bash
# 终端 1
export GH_TOKEN=ghp_xxx LLM_API_KEY=sk-xxx ADMIN_API_KEY=xxx   # 填你的值
python -m uvicorn app:app --host 127.0.0.1 --port 8000
# 终端 2
cd frontend && npm install && npm run dev
# 打开 http://localhost:5173
```

---

更完整的项目说明见 [README.md](README.md)（架构/模块/设计决策），Web 层与部署见 [WEB.md](WEB.md)。
