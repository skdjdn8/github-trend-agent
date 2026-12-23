"""SQLite 持久化层(v5 M2a)。

纯标准库;默认库 data/trend_agent.db,可用 --db 或环境变量 TREND_AGENT_DB 覆盖。
所有 SQL 均参数化。schema 通过 PRAGMA user_version 做幂等迁移。
"""
import json
import os
import sqlite3
from datetime import date as date_cls, datetime, timedelta, timezone

DEFAULT_DB_REL = os.path.join("data", "trend_agent.db")
ENV_DB = "TREND_AGENT_DB"
SCHEMA_VERSION = 4

# ---------------- schema ----------------
_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS repos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name       TEXT NOT NULL UNIQUE,
    github_id       INTEGER,
    lang            TEXT,
    lang_bucket     TEXT,
    age_bucket      TEXT,
    created_at      TEXT,
    description     TEXT,
    stars           INTEGER,
    forks           INTEGER,
    trend_score     REAL,
    gate_result     TEXT,
    first_seen_at   TEXT,
    last_seen_at    TEXT,
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id               INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date                  TEXT NOT NULL,
    stars                 INTEGER,
    forks                 INTEGER,
    velocity              REAL,
    pulse                 REAL,
    unique_contributors   INTEGER,
    commits_30d           INTEGER,
    issues_total          INTEGER,
    issue_close_rate      REAL,
    issue_response_hours  REAL,
    release_count         INTEGER,
    downloads             INTEGER,
    dependents            INTEGER,
    dependents_source     TEXT,
    readme_chars          INTEGER,
    meta_json             TEXT,
    tier2_json            TEXT,
    created_at            TEXT,
    UNIQUE(repo_id, date)
);

CREATE TABLE IF NOT EXISTS scores (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id           INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date              TEXT NOT NULL,
    v30               REAL,
    v7                REAL,
    a                 REAL,
    pulse             REAL,
    growth            REAL,
    adoption_growth   REAL,
    community         REAL,
    pulse_penalty     REAL,
    trend_score       REAL,
    is_proxy          INTEGER NOT NULL DEFAULT 0,
    detail_json       TEXT,
    created_at        TEXT,
    UNIQUE(repo_id, date)
);

CREATE TABLE IF NOT EXISTS picks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date        TEXT NOT NULL,
    channel     TEXT NOT NULL DEFAULT 'daily',
    reason      TEXT,
    verdict     TEXT,
    created_at  TEXT,
    UNIQUE(repo_id, date, channel)
);

CREATE TABLE IF NOT EXISTS labels (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date        TEXT NOT NULL,
    feedback    TEXT,
    dwell_ms    INTEGER,
    source      TEXT,
    created_at  TEXT
);

CREATE TABLE IF NOT EXISTS market_signal_table (
    stack       TEXT PRIMARY KEY,
    level       TEXT NOT NULL,
    source      TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT,
    finished_at   TEXT,
    mode          TEXT,
    status        TEXT,
    summary_json  TEXT
);

CREATE INDEX IF NOT EXISTS idx_snapshots_repo_date ON snapshots(repo_id, date);
CREATE INDEX IF NOT EXISTS idx_scores_repo_date ON scores(repo_id, date);
CREATE INDEX IF NOT EXISTS idx_picks_date ON picks(date);
CREATE INDEX IF NOT EXISTS idx_labels_repo_date ON labels(repo_id, date);
"""

_MIGRATION_V2 = """
CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key       TEXT PRIMARY KEY,
    full_name       TEXT,
    stage           TEXT NOT NULL,
    prompt_version  TEXT,
    model           TEXT,
    provider        TEXT,
    readme_sha      TEXT,
    commit_sha      TEXT,
    release_count   INTEGER,
    result_json     TEXT NOT NULL,
    created_at      TEXT
);

CREATE TABLE IF NOT EXISTS llm_judgments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,
    stage           TEXT NOT NULL,
    status          TEXT,
    cache_key       TEXT,
    verdict         TEXT,
    quality_score   REAL,
    result_json     TEXT,
    error           TEXT,
    created_at      TEXT,
    UNIQUE(repo_id, date, stage)
);

CREATE TABLE IF NOT EXISTS explore_pool (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id         INTEGER NOT NULL UNIQUE REFERENCES repos(id) ON DELETE CASCADE,
    source          TEXT,
    seed_rank       INTEGER,
    added_at        TEXT,
    drawn_at_cycle  INTEGER NOT NULL DEFAULT -1,
    last_drawn_date TEXT,
    draw_count      INTEGER NOT NULL DEFAULT 0,
    active          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS explore_state (
    key             TEXT PRIMARY KEY,
    value           TEXT
);

CREATE TABLE IF NOT EXISTS watchlist (
    repo_id         INTEGER PRIMARY KEY REFERENCES repos(id) ON DELETE CASCADE,
    added_at        TEXT,
    removed_at      TEXT,
    note            TEXT,
    source          TEXT,
    active          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS watchlist_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,
    action          TEXT NOT NULL,
    detail          TEXT,
    created_at      TEXT
);

CREATE TABLE IF NOT EXISTS watchlist_snapshots (
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,
    stars           INTEGER,
    gate_result     TEXT,
    trend_score     REAL,
    PRIMARY KEY(repo_id, date)
);

CREATE TABLE IF NOT EXISTS daily_reports (
    date            TEXT PRIMARY KEY,
    report_json     TEXT NOT NULL,
    created_at      TEXT
);

CREATE TABLE IF NOT EXISTS weekly_reports (
    week            TEXT PRIMARY KEY,
    report_json     TEXT NOT NULL,
    created_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_llm_judgments_date ON llm_judgments(date, stage);
CREATE INDEX IF NOT EXISTS idx_watchlist_events_date ON watchlist_events(date);
"""

_MIGRATION_V3 = """
CREATE TABLE IF NOT EXISTS flywheel_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    date        TEXT NOT NULL,
    action      TEXT NOT NULL,
    detail      TEXT,
    dry_run     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_flywheel_events_date ON flywheel_events(date, action);
CREATE INDEX IF NOT EXISTS idx_labels_source ON labels(source);
"""

def _migration_v4_drop_dead_columns(conn):
    """v4:移除从未使用的死列 stock_tier / content_hash(若存在,兼容老库)。

    新库由 V1 直接建不含这两列;老库在 v3 上还带着,这里条件删除。
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(repos)").fetchall()}
    for c in ("stock_tier", "content_hash"):
        if c in cols:
            conn.execute(f"ALTER TABLE repos DROP COLUMN {c}")


_MIGRATIONS = [
    (1, _MIGRATION_V1),
    (2, _MIGRATION_V2),
    (3, _MIGRATION_V3),
    (4, _migration_v4_drop_dead_columns),
]


def resolve_db_path(cli_db=None, env=None, base_dir=None):
    """优先级:--db > 环境变量 TREND_AGENT_DB > 默认 data/trend_agent.db。"""
    env = os.environ if env is None else env
    if cli_db:
        return cli_db
    if env.get(ENV_DB):
        return env[ENV_DB]
    base = base_dir or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, DEFAULT_DB_REL)


def connect(db_path):
    """打开连接;文件库会自动建父目录。:memory: 原样支持。"""
    if db_path != ":memory:":
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if db_path != ":memory:":
        # WAL:读写不互相阻塞,更贴合 Web 服务"短连接/多读少写"的访问模式
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn):
    """幂等 schema 初始化/迁移。返回当前 schema 版本。"""
    cur = conn.execute("PRAGMA user_version").fetchone()
    version = int(cur[0]) if cur else 0
    for ver, script in _MIGRATIONS:
        if version < ver:
            if callable(script):
                script(conn)          # 支持 Python 迁移(条件 DROP COLUMN 等)
            else:
                conn.executescript(script)
            conn.execute(f"PRAGMA user_version = {int(ver)}")
            conn.commit()
            version = ver
    return version


def schema_version(conn):
    cur = conn.execute("PRAGMA user_version").fetchone()
    return int(cur[0]) if cur else 0


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _date_str(d):
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date_cls):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


# ---------------- repos ----------------
_REPO_COLUMNS = [
    "full_name", "github_id", "lang", "lang_bucket", "age_bucket", "created_at",
    "description", "stars", "forks", "trend_score", "gate_result",
]


def upsert_repo(conn, repo):
    """按 full_name upsert;返回 repo_id。first_seen_at 只在首次插入时写。"""
    full_name = repo.get("full_name")
    if not full_name:
        raise ValueError("upsert_repo 需要 full_name")
    now = repo.get("updated_at") or _utc_now_iso()
    vals = [repo.get(c) for c in _REPO_COLUMNS]
    cols = ", ".join(_REPO_COLUMNS)
    placeholders = ", ".join("?" for _ in _REPO_COLUMNS)
    updates = ", ".join(
        f"{c}=COALESCE(excluded.{c}, repos.{c})" for c in _REPO_COLUMNS if c != "full_name"
    )
    sql = (
        f"INSERT INTO repos ({cols}, first_seen_at, last_seen_at, updated_at) "
        f"VALUES ({placeholders}, ?, ?, ?) "
        f"ON CONFLICT(full_name) DO UPDATE SET {updates}, "
        f"last_seen_at=excluded.last_seen_at, updated_at=excluded.updated_at"
    )
    conn.execute(sql, vals + [now, now, now])
    conn.commit()
    row = conn.execute("SELECT id FROM repos WHERE full_name = ?", (full_name,)).fetchone()
    return int(row["id"])


def get_repo(conn, full_name):
    row = conn.execute("SELECT * FROM repos WHERE full_name = ?", (full_name,)).fetchone()
    return dict(row) if row else None


def get_repo_by_id(conn, repo_id):
    row = conn.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
    return dict(row) if row else None


def list_repos(conn):
    rows = conn.execute("SELECT * FROM repos ORDER BY id").fetchall()
    return [dict(r) for r in rows]


# ---------------- snapshots ----------------
_SNAPSHOT_TIER2_COLUMNS = [
    "unique_contributors", "commits_30d", "issues_total", "issue_close_rate",
    "issue_response_hours", "release_count", "downloads", "dependents",
    "dependents_source", "readme_chars",
]


def _snapshot_dict(row):
    if row is None:
        return None
    d = dict(row)
    try:
        d["meta"] = json.loads(d["meta_json"]) if d.get("meta_json") else None
    except (TypeError, ValueError):
        d["meta"] = None
    try:
        d["tier2"] = json.loads(d["tier2_json"]) if d.get("tier2_json") else None
    except (TypeError, ValueError):
        d["tier2"] = None
    return d


def write_snapshot(conn, repo_id, date, stars, forks=None, velocity=None, pulse=None,
                   meta=None, tier2=None):
    """写入/更新某日 snapshot;tier2 缺失字段存 NULL(表示缺失,不伪造 0)。"""
    date = _date_str(date)
    tier2 = tier2 or {}
    now = _utc_now_iso()
    cols = ["repo_id", "date", "stars", "forks", "velocity", "pulse"] + _SNAPSHOT_TIER2_COLUMNS + [
        "meta_json", "tier2_json", "created_at",
    ]
    vals = [
        repo_id, date, stars, forks, velocity, pulse,
        tier2.get("unique_contributors"),
        tier2.get("commits_30d"),
        tier2.get("issues_total"),
        tier2.get("issue_close_rate"),
        tier2.get("issue_response_hours"),
        tier2.get("release_count"),
        tier2.get("downloads"),
        tier2.get("dependents"),
        tier2.get("dependents_source"),
        tier2.get("readme_chars"),
        json.dumps(meta, ensure_ascii=False) if meta is not None else None,
        json.dumps(tier2, ensure_ascii=False) if tier2 else None,
        now,
    ]
    updates = []
    for c in ["stars", "forks", "velocity", "pulse"] + _SNAPSHOT_TIER2_COLUMNS:
        updates.append(f"{c}=COALESCE(excluded.{c}, snapshots.{c})")
    updates += [
        "meta_json=COALESCE(excluded.meta_json, snapshots.meta_json)",
        "tier2_json=COALESCE(excluded.tier2_json, snapshots.tier2_json)",
    ]
    sql = (
        f"INSERT INTO snapshots ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
        f"ON CONFLICT(repo_id, date) DO UPDATE SET {', '.join(updates)}"
    )
    conn.execute(sql, vals)
    conn.commit()
    row = conn.execute(
        "SELECT id FROM snapshots WHERE repo_id = ? AND date = ?", (repo_id, date)
    ).fetchone()
    return int(row["id"])


def get_snapshot(conn, repo_id, date):
    row = conn.execute(
        "SELECT * FROM snapshots WHERE repo_id = ? AND date = ?", (repo_id, _date_str(date))
    ).fetchone()
    return _snapshot_dict(row)


def get_snapshot_on_or_before(conn, repo_id, date):
    row = conn.execute(
        "SELECT * FROM snapshots WHERE repo_id = ? AND date <= ? ORDER BY date DESC LIMIT 1",
        (repo_id, _date_str(date)),
    ).fetchone()
    return _snapshot_dict(row)


def get_snapshot_days_before(conn, repo_id, date, days):
    """取 <= date - days 的最近一条快照(允许日期有小缺口)。"""
    target = _date_str(date)
    target_dt = datetime.strptime(target, "%Y-%m-%d").date() - timedelta(days=int(days))
    return get_snapshot_on_or_before(conn, repo_id, target_dt.strftime("%Y-%m-%d"))


def _latest_prior_snapshot(conn, repo_id, date):
    row = conn.execute(
        "SELECT * FROM snapshots WHERE repo_id = ? AND date < ? ORDER BY date DESC LIMIT 1",
        (repo_id, _date_str(date)),
    ).fetchone()
    return _snapshot_dict(row)


def load_repo_history(conn, repo_id, date):
    """读取算 v30/a/pulse 与 adoption 增速所需的历史快照。"""
    return {
        "s30": get_snapshot_days_before(conn, repo_id, date, 30),
        "s7": get_snapshot_days_before(conn, repo_id, date, 7),
        "s3": get_snapshot_days_before(conn, repo_id, date, 3),
        "adoption_prev": _latest_prior_snapshot(conn, repo_id, date),
    }


def list_snapshots(conn, repo_id=None):
    if repo_id is None:
        rows = conn.execute("SELECT * FROM snapshots ORDER BY repo_id, date").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM snapshots WHERE repo_id = ? ORDER BY date", (repo_id,)
        ).fetchall()
    return [_snapshot_dict(r) for r in rows]


# ---------------- scores ----------------
_SCORE_COLUMNS = [
    "v30", "v7", "a", "pulse", "growth", "adoption_growth", "community",
    "pulse_penalty", "trend_score", "is_proxy",
]


def write_score(conn, repo_id, date, score):
    date = _date_str(date)
    now = _utc_now_iso()
    cols = ["repo_id", "date"] + _SCORE_COLUMNS + ["detail_json", "created_at"]
    vals = [repo_id, date]
    for c in _SCORE_COLUMNS:
        v = score.get(c)
        if c == "is_proxy":
            v = 1 if v else 0
        vals.append(v)
    detail = score.get("detail")
    vals += [json.dumps(detail, ensure_ascii=False) if detail is not None else None, now]
    updates = ", ".join(f"{c}=excluded.{c}" for c in _SCORE_COLUMNS + ["detail_json"])
    sql = (
        f"INSERT INTO scores ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "
        f"ON CONFLICT(repo_id, date) DO UPDATE SET {updates}"
    )
    conn.execute(sql, vals)
    conn.commit()


def list_scores(conn, date=None):
    if date is None:
        rows = conn.execute("SELECT * FROM scores ORDER BY repo_id, date").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM scores WHERE date = ? ORDER BY repo_id", (_date_str(date),)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["detail"] = json.loads(d["detail_json"]) if d.get("detail_json") else None
        except (TypeError, ValueError):
            d["detail"] = None
        out.append(d)
    return out


# ---------------- market signals ----------------
def upsert_market_signal(conn, stack, level, source, updated_at):
    """写入/更新单条市场信号;完整保留调用方给的 source 与 updated_at。"""
    if not stack or not level:
        raise ValueError("stack/level 不能为空")
    conn.execute(
        "INSERT INTO market_signal_table (stack, level, source, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(stack) DO UPDATE SET level=excluded.level, source=excluded.source, "
        "updated_at=excluded.updated_at",
        (stack, level, source, str(updated_at)),
    )
    conn.commit()


def get_market_signal(conn, stack):
    row = conn.execute(
        "SELECT * FROM market_signal_table WHERE stack = ?", (stack,)
    ).fetchone()
    return dict(row) if row else None


def get_market_signals(conn):
    """返回 {stack: {level, source, updated_at}}。"""
    rows = conn.execute("SELECT * FROM market_signal_table ORDER BY stack").fetchall()
    return {
        r["stack"]: {"level": r["level"], "source": r["source"], "updated_at": r["updated_at"]}
        for r in rows
    }


def import_market_signals(conn, data):
    """批量导入。data: {stack: {level, source, updated_at}} 或 list[dict]。返回条数。"""
    items = []
    if isinstance(data, dict):
        for stack, sig in data.items():
            if not isinstance(sig, dict):
                continue
            items.append((stack, sig.get("level"), sig.get("source"), sig.get("updated_at")))
    else:
        for sig in data or []:
            items.append((sig.get("stack"), sig.get("level"), sig.get("source"), sig.get("updated_at")))
    count = 0
    for stack, level, source, updated_at in items:
        if not stack or not level or not updated_at:
            raise ValueError(f"市场信号缺少必要字段: stack={stack!r} level={level!r} updated_at={updated_at!r}")
        conn.execute(
            "INSERT INTO market_signal_table (stack, level, source, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(stack) DO UPDATE SET level=excluded.level, source=excluded.source, "
            "updated_at=excluded.updated_at",
            (stack, level, source, str(updated_at)),
        )
        count += 1
    conn.commit()
    return count


# ---------------- picks / labels ----------------
def add_pick(conn, repo_id, date, reason=None, verdict=None, channel="daily"):
    date = _date_str(date)
    channel = channel or "daily"
    now = _utc_now_iso()
    conn.execute(
        "INSERT INTO picks (repo_id, date, channel, reason, verdict, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(repo_id, date, channel) DO UPDATE SET reason=excluded.reason, "
        "verdict=excluded.verdict",
        (repo_id, date, channel, reason, verdict, now),
    )
    conn.commit()
    row = conn.execute(
        "SELECT id FROM picks WHERE repo_id = ? AND date = ? AND channel = ?",
        (repo_id, date, channel),
    ).fetchone()
    return int(row["id"])


def list_picks(conn, date=None):
    if date is None:
        rows = conn.execute(
            "SELECT p.*, r.full_name FROM picks p JOIN repos r ON r.id = p.repo_id "
            "ORDER BY p.date, p.id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT p.*, r.full_name FROM picks p JOIN repos r ON r.id = p.repo_id "
            "WHERE p.date = ? ORDER BY p.id",
            (_date_str(date),),
        ).fetchall()
    return [dict(r) for r in rows]


def add_label(conn, repo_id, date, feedback, dwell_ms=None, source=None):
    now = _utc_now_iso()
    cur = conn.execute(
        "INSERT INTO labels (repo_id, date, feedback, dwell_ms, source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (repo_id, _date_str(date), feedback, dwell_ms, source, now),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_labels(conn, repo_id=None, date=None):
    sql = "SELECT l.*, r.full_name FROM labels l JOIN repos r ON r.id = l.repo_id"
    where, params = [], []
    if repo_id is not None:
        where.append("l.repo_id = ?")
        params.append(repo_id)
    if date is not None:
        where.append("l.date = ?")
        params.append(_date_str(date))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY l.date, l.id"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


# ---------------- profiles / runs ----------------
def set_profile(conn, key, value):
    conn.execute(
        "INSERT INTO profiles (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), _utc_now_iso()),
    )
    conn.commit()


def get_profile(conn, key, default=None):
    row = conn.execute("SELECT value FROM profiles WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        return row["value"]


def record_run(conn, started_at, finished_at, mode, status, summary=None):
    cur = conn.execute(
        "INSERT INTO runs (started_at, finished_at, mode, status, summary_json) "
        "VALUES (?, ?, ?, ?, ?)",
        (started_at, finished_at, mode, status,
         json.dumps(summary, ensure_ascii=False) if summary is not None else None),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------------- LLM cache / judgments ----------------
def get_llm_cache(conn, cache_key):
    row = conn.execute("SELECT * FROM llm_cache WHERE cache_key = ?", (cache_key,)).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["result"] = json.loads(d["result_json"])
    except (TypeError, ValueError):
        d["result"] = None
    return d


def put_llm_cache(conn, cache_key, result, stage, prompt_version, model, provider=None,
                  full_name=None, readme_sha=None, commit_sha=None, release_count=None):
    conn.execute(
        "INSERT INTO llm_cache (cache_key, full_name, stage, prompt_version, model, provider, "
        "readme_sha, commit_sha, release_count, result_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(cache_key) DO UPDATE SET result_json=excluded.result_json, "
        "model=excluded.model, provider=excluded.provider, created_at=excluded.created_at",
        (cache_key, full_name, stage, prompt_version, model, provider, readme_sha,
         commit_sha, release_count, json.dumps(result, ensure_ascii=False), _utc_now_iso()),
    )
    conn.commit()


def save_llm_judgment(conn, repo_id, date, stage, status, cache_key=None, verdict=None,
                      quality_score=None, result=None, error=None):
    conn.execute(
        "INSERT INTO llm_judgments (repo_id, date, stage, status, cache_key, verdict, "
        "quality_score, result_json, error, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(repo_id, date, stage) DO UPDATE SET status=excluded.status, "
        "cache_key=excluded.cache_key, verdict=excluded.verdict, "
        "quality_score=excluded.quality_score, result_json=excluded.result_json, "
        "error=excluded.error, created_at=excluded.created_at",
        (repo_id, _date_str(date), stage, status, cache_key, verdict, quality_score,
         json.dumps(result, ensure_ascii=False) if result is not None else None,
         error, _utc_now_iso()),
    )
    conn.commit()


def list_llm_judgments(conn, date=None, stage=None):
    sql = ("SELECT j.*, r.full_name FROM llm_judgments j JOIN repos r ON r.id = j.repo_id")
    where, params = [], []
    if date is not None:
        where.append("j.date = ?")
        params.append(_date_str(date))
    if stage is not None:
        where.append("j.stage = ?")
        params.append(stage)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY j.repo_id, j.stage"
    out = []
    for r in conn.execute(sql, params).fetchall():
        d = dict(r)
        try:
            d["result"] = json.loads(d["result_json"]) if d.get("result_json") else None
        except (TypeError, ValueError):
            d["result"] = None
        out.append(d)
    return out


def count_llm_cache(conn, stage=None):
    if stage is None:
        row = conn.execute("SELECT COUNT(*) AS c FROM llm_cache").fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) AS c FROM llm_cache WHERE stage = ?", (stage,)).fetchone()
    return int(row["c"]) if row else 0


# ---------------- reports (daily / weekly) ----------------
def get_daily_report(conn, date):
    row = conn.execute("SELECT * FROM daily_reports WHERE date = ?", (_date_str(date),)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["report_json"])
    except (TypeError, ValueError):
        return None


def save_daily_report(conn, date, report):
    conn.execute(
        "INSERT INTO daily_reports (date, report_json, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT(date) DO UPDATE SET report_json=excluded.report_json",
        (_date_str(date), json.dumps(report, ensure_ascii=False), _utc_now_iso()),
    )
    conn.commit()


def get_weekly_report(conn, week):
    row = conn.execute("SELECT * FROM weekly_reports WHERE week = ?", (str(week),)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["report_json"])
    except (TypeError, ValueError):
        return None


def save_weekly_report(conn, week, report):
    conn.execute(
        "INSERT INTO weekly_reports (week, report_json, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT(week) DO UPDATE SET report_json=excluded.report_json",
        (str(week), json.dumps(report, ensure_ascii=False), _utc_now_iso()),
    )
    conn.commit()


def delete_daily_report(conn, date):
    """删除某日缓存日报,使下次 generate_daily 重新生成(数据变化时失效缓存)。"""
    conn.execute("DELETE FROM daily_reports WHERE date = ?", (_date_str(date),))
    conn.commit()


def delete_weekly_report(conn, week):
    """删除某周缓存周报,使下次 generate_weekly 重新生成(数据变化时失效缓存)。"""
    conn.execute("DELETE FROM weekly_reports WHERE week = ?", (str(week),))
    conn.commit()
