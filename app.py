"""GitHub 趋势 Agent — Web 服务层(FastAPI)。

把已有 CLI 管线包装成 HTTP API,供前端(Vue)调用。核心逻辑(纯标准库、零依赖)零改动,
本层只做:路由、JSON 序列化、DB 连接管理。仅本层引入 fastapi / uvicorn 依赖。

运行:
    python -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
    (交互式 API 文档: http://127.0.0.1:8000/docs)

端点:
    GET  /healthz               就绪检查(不打印任何密钥)
    GET  /api/overview          仓库列表 + 可用日期/周 + 计数(前端首页数据)
    GET  /api/daily/{date}      某日 daily 报告(v5 四栏)
    GET  /api/weekly/{week}     某周 weekly 报告(top10 + 主题 + 动量)
    GET  /api/profile           用户画像(个性化偏好)
    GET  /api/flywheel          飞轮计划(dry-run,不写库)
    GET  /api/market            语言级市场信号
    POST /api/feedback          记录一条用户反馈(up/down/star)
    POST /api/scan              跑一次离线闭环,种演示数据(fixture + mock LLM,不联网)
"""
from __future__ import annotations

import io
import logging
import os
import secrets
import threading
import time
import uuid
from contextlib import redirect_stdout
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logger = logging.getLogger("trend_agent.web")

_STARTED_AT = datetime.now(timezone.utc)

import config
import daily_report
import feedback
import flywheel
import llm
import offline
import profile as profile_mod
import storage
import weekly

DB_ENV = "TREND_AGENT_DB"
REPORT_DIR_ENV = "TREND_AGENT_REPORT_DIR"
ADMIN_KEY_ENV = "ADMIN_API_KEY"


def _db_path() -> str:
    return os.environ.get(DB_ENV) or storage.resolve_db_path(None)


def _log_path() -> str:
    """日志文件路径:与 DB 同目录,容器里在 /app/data(持久化),本地在 data/(已 gitignore)。"""
    db = _db_path()
    if db == ":memory:":
        base = os.path.dirname(os.path.abspath(__file__))
        return os.path.join(base, "logs", "backend.log")
    return os.path.join(os.path.dirname(os.path.abspath(db)), "backend.log")


def _setup_logging() -> None:
    path = _log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


_setup_logging()


def _report_dir() -> str:
    return os.environ.get(REPORT_DIR_ENV) or config.DEFAULT_REPORT_DIR


def _cfg() -> config.AgentConfig:
    return config.AgentConfig(db_path=_db_path(), report_dir=_report_dir())


def _conn():
    conn = storage.connect(_db_path())
    storage.init_db(conn)
    return conn


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _monday_of_week(week_str: str):
    """'2026-W52' -> 该周周一的 date。"""
    try:
        return datetime.strptime(week_str + "-1", "%G-W%V-%u").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"非法 week 格式: {week_str!r}(应为 YYYY-Www)")


app = FastAPI(
    title="GitHub 趋势 Agent API",
    version="1.0.0",
    description=(
        "发现新 GitHub 项目 → trend_score(热度)→ gate(需求信号三态)→ 两级 LLM 深判 "
        "→ daily/weekly 报告 → 反馈/画像/飞轮/校准。本 API 复用纯标准库核心逻辑,零改动。"
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """结构化请求日志:方法、路径、状态码、耗时(毫秒)。"""
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000, 1)
    logger.info("%s %s -> %s (%sms)", request.method, request.url.path,
                response.status_code, duration_ms)
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """兜底 500:记录完整堆栈,对外只返回一句话,不泄漏内部细节。"""
    logger.exception("未处理异常 %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "内部错误"})


ADMIN_KEY_PLACEHOLDER = "change-me-to-a-long-random-string"


def _admin_key_state() -> str:
    """管理密钥配置状态:'ok' | 'missing' | 'placeholder'。"""
    key = os.environ.get(ADMIN_KEY_ENV, "")
    if not key:
        return "missing"
    if key == ADMIN_KEY_PLACEHOLDER:
        return "placeholder"
    return "ok"


def require_admin(request: Request) -> None:
    """写操作鉴权:要求请求头 X-Admin-Key 与环境变量 ADMIN_API_KEY 匹配(常量时间比较)。

    - 未配置 ADMIN_API_KEY(或仍是 .env.example 的示例占位值)→ 写操作被禁用(503),
      避免"忘了配就裸奔",也避免所有人都知道占位值的"假密钥"。
    - 已配置但头不匹配 → 401。
    """
    state = _admin_key_state()
    if state == "missing":
        raise HTTPException(status_code=503, detail="服务未配置 ADMIN_API_KEY,写操作已禁用")
    if state == "placeholder":
        raise HTTPException(
            status_code=503,
            detail="ADMIN_API_KEY 仍是示例占位值,请改成你自己的随机密钥后再试")
    key = os.environ.get(ADMIN_KEY_ENV, "")
    supplied = request.headers.get("X-Admin-Key", "")
    # 按字节比较:compare_digest 对含非 ASCII 字符的 str 会抛 TypeError(导致 500 而非 401)
    if not secrets.compare_digest(supplied.encode("utf-8"), key.encode("utf-8")):
        raise HTTPException(status_code=401, detail="管理密钥错误(检查顶部 🔑 是否与 .env 的 ADMIN_API_KEY 一致)")


class FeedbackIn(BaseModel):
    full_name: str = Field(..., description="仓库全名,如 ollama/ollama")
    signal: str = Field(..., description="up | down | star")
    date: str | None = Field(None, description="YYYY-MM-DD,缺省今天")
    dwell_ms: int | None = Field(None, ge=0, description="停留毫秒,可选")
    source: str = Field("web", description="反馈来源,如实记录")


@app.get("/healthz")
def healthz():
    """就绪检查:DB 是否可用 + 各表计数 + 最近一次运行 + LLM 状态(不打印密钥)。"""
    conn = _conn()
    try:
        counts = {}
        for table in ("repos", "scores", "labels", "llm_judgments",
                      "daily_reports", "weekly_reports", "flywheel_events"):
            counts[table] = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
        last_run = conn.execute(
            "SELECT mode, status, started_at FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        provider = llm.get_provider(env=os.environ, mock=False, cfg=_cfg())
        return {
            "status": "ok",
            "db_path": _db_path(),
            "auth_configured": _admin_key_state() == "ok",
            "uptime_seconds": round((_now() - _STARTED_AT).total_seconds(), 1),
            "counts": counts,
            "last_run": {
                "mode": last_run["mode"], "status": last_run["status"],
                "started_at": last_run["started_at"],
            } if last_run else None,
            "llm_status": llm.llm_status(provider),
            "time": _now().isoformat(),
        }
    finally:
        conn.close()


@app.get("/api/logs", dependencies=[Depends(require_admin)])
def get_logs(lines: int = 100):
    """返回后端日志的最后 N 行,便于排查问题。需管理密钥(会泄漏内部路径/状态)。"""
    lines = max(min(int(lines), 1000), 1)
    path = _log_path()
    if not os.path.exists(path):
        return {"path": path, "lines": [], "total": 0, "note": "暂无日志文件"}
    with open(path, encoding="utf-8", errors="replace") as f:
        content = f.read().splitlines()
    return {"path": path, "lines": content[-lines:], "total": len(content)}


@app.get("/api/overview")
def overview(limit: int | None = None, offset: int = 0):
    """首页数据:仓库列表(带 trend_score/gate)+ 可用日期/周 + 市场信号。

    limit/offset 用于仓库列表分页;默认返回全部(便于前端首屏)。
    """
    conn = _conn()
    try:
        repos = storage.list_repos(conn)
        scores = storage.list_scores(conn)
        daily_dates = sorted({s["date"] for s in scores})
        weekly_weeks = sorted({weekly.week_key(d) for d in daily_dates})
        scored = [
            {
                "full_name": r.get("full_name"),
                "lang": r.get("lang"),
                "lang_bucket": r.get("lang_bucket"),
                "description": r.get("description"),
                "stars": r.get("stars"),
                "forks": r.get("forks"),
                "trend_score": r.get("trend_score"),
                "gate_result": r.get("gate_result"),
            }
            for r in repos
            if r.get("trend_score") is not None
        ]
        total = len(scored)
        if limit is not None and limit > 0:
            scored = scored[offset:offset + limit]
        return {
            "repos": scored,
            "total_repos": total,
            "daily_dates": daily_dates,
            "weekly_weeks": weekly_weeks,
            "market_signals": storage.get_market_signals(conn),
        }
    finally:
        conn.close()


@app.get("/api/daily/{date}")
def get_daily(date: str):
    """某日 daily 报告(四栏);已存在则幂等复用,否则现场生成。"""
    conn = _conn()
    try:
        report = daily_report.generate_daily(
            conn, date, cfg=_cfg(), report_dir=_report_dir())
        return report
    finally:
        conn.close()


@app.get("/api/weekly/{week}")
def get_weekly(week: str):
    """某周 weekly 报告(top10 + 主题 + 动量);week 形如 2026-W52。"""
    conn = _conn()
    try:
        monday = _monday_of_week(week)
        report = weekly.generate_weekly(conn, monday, cfg=_cfg(), report_dir=_report_dir())
        return report
    finally:
        conn.close()


@app.get("/api/profile")
def get_profile():
    conn = _conn()
    try:
        return profile_mod.get_profile(conn) or {"present": False}
    finally:
        conn.close()


@app.get("/api/flywheel")
def get_flywheel(date: str | None = None):
    """飞轮计划(dry-run,不写库):晋升/降级/淘汰 + 探索预算变化。"""
    conn = _conn()
    try:
        return flywheel.evaluate(conn, date=date, cfg=_cfg())
    finally:
        conn.close()


@app.get("/api/market")
def get_market():
    conn = _conn()
    try:
        return storage.get_market_signals(conn)
    finally:
        conn.close()


@app.post("/api/feedback", dependencies=[Depends(require_admin)])
def post_feedback(item: FeedbackIn):
    """记录一条用户反馈(up/down/star),幂等去重,source 如实落库。"""
    conn = _conn()
    try:
        try:
            result = feedback.record(
                conn, item.full_name, item.signal,
                date=item.date, dwell_ms=item.dwell_ms, source=item.source)
        except feedback.FeedbackError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return result
    finally:
        conn.close()


# ---------------- 扫描后台任务 ----------------
# 批处理(真实扫描 + 两级 LLM)可能跑几分钟,不能阻塞在请求线程里。
# 用进程内任务表 + 后台线程执行,前端拿到 job_id 后轮询 GET /api/scan/{job_id} 看进度。
# 局限(单机自托管可接受):任务表在进程内存里(重启即丢),不做分布式/持久化队列。
_JOBS: dict = {}
_JOBS_LOCK = threading.Lock()
_MAX_JOBS = 50          # 防止反复扫描导致任务表无限增长


def _new_scan_job() -> str:
    job_id = uuid.uuid4().hex[:12]
    with _JOBS_LOCK:
        # 超出上限时按插入顺序删除已结束的旧任务(保留 running)
        for old_id in list(_JOBS):
            if len(_JOBS) < _MAX_JOBS:
                break
            if _JOBS[old_id]["status"] != "running":
                _JOBS.pop(old_id, None)
        _JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "phase": "排队中",
            "progress": 0,
            "started_at": _now().isoformat(),
            "finished_at": None,
            "result": None,
            "error": None,
            "log": None,
        }
    return job_id


def _set_job(job_id: str, **kw) -> None:
    with _JOBS_LOCK:
        _JOBS[job_id].update(kw)


def _active_scan_job_id() -> str | None:
    """返回当前正在跑的扫描 job_id;没有则 None。单飞闸门:同一时间只允许一个扫描。"""
    with _JOBS_LOCK:
        for jid, j in _JOBS.items():
            if j["status"] == "running":
                return jid
    return None


def _scan_summary(rc: int, smode: str, note: str):
    conn = _conn()
    try:
        daily_dates = sorted({s["date"] for s in storage.list_scores(conn)})
        return {
            "rc": rc,
            "mode": smode,
            "note": note,
            "daily_dates": daily_dates,
            "weekly_weeks": sorted({weekly.week_key(d) for d in daily_dates}),
        }
    finally:
        conn.close()


def _run_scan_job(job_id: str, mode: str) -> None:
    """后台线程执行扫描;stdout 捕获进日志/任务,rc!=0 视为失败(不再假报 done)。"""
    cfg = _cfg()
    now = _now()
    token = os.environ.get("GH_TOKEN")

    def prog(phase, done=None, total=None, note=None):
        payload = {"phase": phase}
        if done is not None and total:
            payload["progress"] = round(done / total * 100)
        if note:
            payload["phase"] = f"{phase}: {note}"
        _set_job(job_id, **payload)

    do_real = (mode == "real") or (mode not in ("offline", "m3") and bool(token))
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            if do_real:
                if not token:
                    _set_job(job_id, status="error", finished_at=_now().isoformat(),
                             error="未配置 GH_TOKEN,无法真实扫描")
                    return
                import main as main_mod
                rc = main_mod._run_real(cfg, now, progress=prog)
                if rc != 0:
                    _set_job(job_id, status="error", finished_at=_now().isoformat(),
                             error=f"真实扫描失败(退出码 rc={rc}),详见日志")
                    return
                _set_job(job_id, status="done", finished_at=_now().isoformat(), progress=100,
                         phase="完成", result=_scan_summary(
                             rc, "real", "真实 GitHub 扫描(GH_TOKEN 已配置)"))
            else:
                prog("离线闭环", 0, 1)
                seed_data = _seed()
                rc = offline.run_offline_m3(cfg, now, seed_data=seed_data) if mode == "m3" \
                    else offline.run_offline(cfg, now, seed_data=seed_data)
                if rc != 0:
                    _set_job(job_id, status="error", finished_at=_now().isoformat(),
                             error=f"离线扫描失败(退出码 rc={rc}),详见日志")
                    return
                _set_job(job_id, status="done", finished_at=_now().isoformat(), progress=100,
                         phase="完成", result=_scan_summary(
                             rc, "offline",
                             "离线演示数据(未配置 GH_TOKEN 或显式 offline);配置 GH_TOKEN 后跑真实扫描"))
    except Exception as e:
        _set_job(job_id, status="error", finished_at=_now().isoformat(),
                 error=f"{type(e).__name__}: {e}")
    finally:
        log_text = buf.getvalue()
        if log_text:
            # 扫描诊断(原 print → stdout)现在落进 /api/logs 的文件,后台也能查到
            logger.info("扫描 job=%s 输出:\n%s", job_id, log_text[-20000:])
            _set_job(job_id, log=log_text[-8000:])


@app.post("/api/scan", dependencies=[Depends(require_admin)], status_code=202)
def scan(mode: str = "auto"):
    """扫描入口(后台任务)。立即返回 job_id,用 GET /api/scan/{job_id} 轮询进度。

    - mode="real"     强制真实 GitHub 扫描(无 GH_TOKEN 报错)
    - mode="offline"/"m3"  强制离线演示(fixture + mock LLM)
    - mode="auto"(默认)  有 GH_TOKEN 跑真实,否则降级离线(明确标注)
    """
    active = _active_scan_job_id()
    if active:
        raise HTTPException(status_code=409, detail=f"已有扫描进行中(job_id={active}),请等待完成")
    job_id = _new_scan_job()
    threading.Thread(target=_run_scan_job, args=(job_id, mode), daemon=True).start()
    return {"job_id": job_id, "status": "running"}


@app.get("/api/scan/{job_id}", dependencies=[Depends(require_admin)])
def scan_status(job_id: str):
    """查询某次扫描任务的状态/进度/结果(需管理密钥,结果含数据日期等内部信息)。"""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"无此扫描任务: {job_id}")
    return job


def _seed():
    """读取市场信号 seed(语言级 demand 信号)。"""
    seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    with open(seed_path, encoding="utf-8") as f:
        import json
        return json.load(f)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
