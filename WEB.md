# Web 全栈层（FastAPI + Vue 3）

把纯 CLI 管线包装成「HTTP 服务 + 前端仪表盘」。核心逻辑（`storage / scoring / gate / llm / daily_report / weekly / feedback / flywheel / calibration / scheduler`）**零改动**，本层只做路由、JSON 序列化、DB 连接管理和展示。

## 架构

```
浏览器(Vue 3 + ECharts)  ──HTTP──>  FastAPI(app.py)  ──import──>  现有纯标准库核心管线
   localhost:5173                     localhost:8000                    (storage / scoring / gate / llm / ...)
                                          └── SQLite(data/trend_agent.db)
```

- 后端 `app.py`：每个 CLI 命令对应一个 HTTP 接口，直接 import 现有模块。
- 前端 `frontend/`：Vue 3 + Vite + ECharts；开发态由 Vite proxy 把 `/api`、`/healthz` 转发到后端。
- 核心管线保持**纯标准库、零第三方依赖**；只有 `app.py` 这一层引入 `fastapi` / `uvicorn`（见 `requirements-web.txt`）。

## 后端接口

| 方法 | 路径 | 复用模块 |
|---|---|---|
| GET | `/healthz` | 就绪检查（不打印密钥） |
| GET | `/api/overview` | 仓库列表 + 可用日期/周 + 市场信号 |
| GET | `/api/daily/{date}` | daily_report |
| GET | `/api/weekly/{week}` | weekly |
| GET | `/api/profile` | profile |
| GET | `/api/flywheel` | flywheel（dry-run，不写库） |
| GET | `/api/market` | 市场信号 |
| POST | `/api/feedback` | feedback（up/down/star） |
| POST | `/api/scan` | offline（种演示数据，fixture + mock LLM） |

交互式文档：`http://127.0.0.1:8000/docs`。

## 运行

```bash
# 1) 后端（首次会提示装依赖：pip install -r requirements-web.txt）
cd C:\Users\32787\github-trend-agent-deliverable\project\github-trend-agent
python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload

# 2) 前端（另开一个终端）
cd frontend
npm install        # 首次
npm run dev        # http://localhost:5173
```

打开 `http://localhost:5173`，点「扫描数据」跑一次离线闭环，即可看到趋势榜、日报四栏、周报 top10、市场信号与画像。

### Docker 部署（生产形态）

```bash
# 一条命令起两个容器：backend(FastAPI) + frontend(nginx 托管静态文件并反代 /api)
docker compose up --build

# 访问 http://localhost:8080
# 停掉：docker compose down    （加 -v 连同 SQLite 数据卷一起删）
```

- `backend`：`python:3.12-slim` + uvicorn，仅暴露内部 8000（不对外）。
- `frontend`：多阶段构建（`node:20-alpine` 编 Vue → `nginx:alpine` 托管 `dist/` 并反代 `/api`、`/healthz`）。
- SQLite 数据挂命名卷 `trend_data`，重启不丢；`healthcheck` + `depends_on: condition: service_healthy` 保证前端只在后端就绪后启动。
- 容器里 `data/` 与 `logs/` 均不参与镜像（见 `.dockerignore`）。

## 数据说明

前端默认展示的是**离线闭环**数据（fixture 仓库 + mock LLM + fixture 反馈），已明确标记、不联网、不代表真实结果。要跑真实数据，需在环境变量配置 `GH_TOKEN` 与 LLM key，再走 CLI 的真实扫描路径（`main.py`），前端会自动读取同一 DB。

## 与核心管线的关系

- 核心模块**不 import** 任何 web 依赖；`app.py` / `frontend/` 可以整个删掉而不影响 CLI 与 204 条测试。
- 数据库共用：前端读写的就是 `main.py --offline-m3` 等命令生成的同一个 `data/trend_agent.db`。
