"""最小关注池(v5 ⑥ 的 M3 接口预留):add / remove / list + daily 变化展示。

- 只做最小持久化与事件记录;完整画像/晋升淘汰/飞轮规则留给 M3。
- 不用 mock 冒充真实用户反馈:source 字段如实记录来源(manual/fixture 等)。
- daily 变化区分 added / removed / changed(与上一日快照对比 stars/gate/trend_score)。
"""
from datetime import datetime, timezone

import storage


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _date_str(d):
    if d is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return str(d)[:10]


def _ensure_repo(conn, full_name):
    repo = storage.get_repo(conn, full_name)
    if repo:
        return repo["id"]
    return storage.upsert_repo(conn, {"full_name": full_name})


def _add_event(conn, repo_id, date, action, detail=None):
    exists = conn.execute(
        "SELECT id FROM watchlist_events WHERE repo_id = ? AND date = ? AND action = ?",
        (repo_id, date, action),
    ).fetchone()
    if exists:
        return False
    conn.execute(
        "INSERT INTO watchlist_events (repo_id, date, action, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (repo_id, date, action, detail, _utc_now_iso()),
    )
    conn.commit()
    return True


def add(conn, full_name, date=None, note=None, source="manual"):
    """加入关注池;重复 add 幂等。返回 {"full_name","action":"added"|"unchanged"}。"""
    if not full_name:
        raise ValueError("关注池需要 full_name")
    date = _date_str(date)
    rid = _ensure_repo(conn, full_name)
    row = conn.execute("SELECT * FROM watchlist WHERE repo_id = ?", (rid,)).fetchone()
    was_active = bool(row and row["active"])
    now = _utc_now_iso()
    if row:
        conn.execute(
            "UPDATE watchlist SET active = 1, removed_at = NULL, note = COALESCE(?, note), "
            "source = COALESCE(?, source), added_at = ? WHERE repo_id = ?",
            (note, source, row["added_at"] if was_active else now, rid),
        )
    else:
        conn.execute(
            "INSERT INTO watchlist (repo_id, added_at, note, source, active) VALUES (?, ?, ?, ?, 1)",
            (rid, now, note, source),
        )
    conn.commit()
    if not was_active:
        _add_event(conn, rid, date, "added", note or f"source={source}")
        return {"full_name": full_name, "action": "added"}
    return {"full_name": full_name, "action": "unchanged"}


def remove(conn, full_name, date=None, detail=None):
    """移出关注池;不存在/已移出返回 unchanged。"""
    date = _date_str(date)
    repo = storage.get_repo(conn, full_name)
    if not repo:
        return {"full_name": full_name, "action": "not_found"}
    row = conn.execute("SELECT * FROM watchlist WHERE repo_id = ?", (repo["id"],)).fetchone()
    if not row or not row["active"]:
        return {"full_name": full_name, "action": "unchanged"}
    conn.execute(
        "UPDATE watchlist SET active = 0, removed_at = ? WHERE repo_id = ?",
        (_utc_now_iso(), repo["id"]),
    )
    conn.commit()
    _add_event(conn, repo["id"], date, "removed", detail)
    return {"full_name": full_name, "action": "removed"}


def list_watchlist(conn, active_only=True):
    sql = ("SELECT w.*, r.full_name, r.lang, r.stars, r.gate_result, r.trend_score "
           "FROM watchlist w JOIN repos r ON r.id = w.repo_id")
    if active_only:
        sql += " WHERE w.active = 1"
    sql += " ORDER BY w.added_at, r.full_name"
    out = []
    for row in conn.execute(sql).fetchall():
        d = dict(row)
        d["active"] = bool(d["active"])
        out.append(d)
    return out


def list_events(conn, date=None):
    sql = ("SELECT e.*, r.full_name FROM watchlist_events e JOIN repos r ON r.id = e.repo_id")
    params = []
    if date is not None:
        sql += " WHERE e.date = ?"
        params.append(_date_str(date))
    sql += " ORDER BY e.date, e.id"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _previous_snapshot(conn, repo_id, date):
    row = conn.execute(
        "SELECT * FROM watchlist_snapshots WHERE repo_id = ? AND date < ? ORDER BY date DESC LIMIT 1",
        (repo_id, date),
    ).fetchone()
    return dict(row) if row else None


def daily_changes(conn, date=None, state_by_name=None):
    """计算某日关注池变化:added/removed 来自事件;changed 与上一日快照对比。幂等。"""
    date = _date_str(date)
    state_by_name = state_by_name or {}
    events = list_events(conn, date=date)
    added, removed, changed = [], [], []
    for ev in events:
        if ev["action"] == "added":
            added.append({"full_name": ev["full_name"], "detail": ev["detail"]})
        elif ev["action"] == "removed":
            removed.append({"full_name": ev["full_name"], "detail": ev["detail"]})
    for w in list_watchlist(conn, active_only=True):
        name = w["full_name"]
        state = state_by_name.get(name) or {}
        cur = {
            "stars": state.get("stars", w.get("stars")),
            "gate_result": state.get("gate_result", w.get("gate_result")),
            "trend_score": state.get("trend_score", w.get("trend_score")),
        }
        prev = _previous_snapshot(conn, w["repo_id"], date)
        if prev:
            diffs = {}
            for field in ("stars", "gate_result", "trend_score"):
                if prev.get(field) != cur.get(field):
                    diffs[field] = {"from": prev.get(field), "to": cur.get(field)}
            if diffs:
                detail = "; ".join(f"{k}: {v['from']}→{v['to']}" for k, v in diffs.items())
                if _add_event(conn, w["repo_id"], date, "changed", detail):
                    changed.append({"full_name": name, "detail": detail, "diffs": diffs})
                elif not any(c["full_name"] == name for c in changed):
                    changed.append({"full_name": name, "detail": detail, "diffs": diffs})
        conn.execute(
            "INSERT INTO watchlist_snapshots (repo_id, date, stars, gate_result, trend_score) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(repo_id, date) DO UPDATE SET "
            "stars=excluded.stars, gate_result=excluded.gate_result, trend_score=excluded.trend_score",
            (w["repo_id"], date, cur["stars"], cur["gate_result"], cur["trend_score"]),
        )
    conn.commit()
    return {"added": added, "removed": removed, "changed": changed}
