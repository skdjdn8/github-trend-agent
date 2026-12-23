"""探索池(v5 ⑧):持久化 fail/探索候选,每日抽取 1–2 条、轮转、耗尽前不重复。

- 只收纳 gate=fail 或显式注入的探索候选,绝不与 gate=pass 的熟悉项混用。
- 重复注入幂等(按 repo_id 唯一),不会产生重复行。
- 支持显式 seed 列表与重排(seed_rank),以及确定性随机(传 seed 参数)。
- 轮转:每个周期内已抽过的项目不重复;全部抽完(耗尽)后自动进入下一周期。
"""
import json
import random
from datetime import datetime, timezone

import storage

STATE_CYCLE_KEY = "cycle"
STATE_DRAW_KEY = "last_draw"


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


def get_cycle(conn):
    row = conn.execute("SELECT value FROM explore_state WHERE key = ?", (STATE_CYCLE_KEY,)).fetchone()
    if not row:
        return 0
    try:
        return int(json.loads(row["value"]))
    except (TypeError, ValueError):
        return 0


def _set_cycle(conn, cycle):
    conn.execute(
        "INSERT INTO explore_state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (STATE_CYCLE_KEY, json.dumps(int(cycle))),
    )
    conn.commit()


def _get_last_draw(conn):
    row = conn.execute("SELECT value FROM explore_state WHERE key = ?", (STATE_DRAW_KEY,)).fetchone()
    if not row:
        return None
    try:
        val = json.loads(row["value"])
        return val if isinstance(val, dict) else None
    except (TypeError, ValueError):
        return None


def _set_last_draw(conn, date, items):
    conn.execute(
        "INSERT INTO explore_state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (STATE_DRAW_KEY, json.dumps({"date": date, "items": items}, ensure_ascii=False)),
    )
    conn.commit()


def add_repo(conn, full_name, source="manual", seed_rank=None, active=True):
    """加入探索池;重复注入幂等。返回 {"full_name", "added": bool}。"""
    if not full_name:
        raise ValueError("探索池需要 full_name")
    rid = _ensure_repo(conn, full_name)
    existing = conn.execute(
        "SELECT * FROM explore_pool WHERE repo_id = ?", (rid,)
    ).fetchone()
    if existing:
        if seed_rank is not None:
            conn.execute("UPDATE explore_pool SET seed_rank = ? WHERE repo_id = ?",
                         (int(seed_rank), rid))
        if active and not existing["active"]:
            conn.execute("UPDATE explore_pool SET active = 1 WHERE repo_id = ?", (rid,))
        conn.commit()
        return {"full_name": full_name, "added": False}
    conn.execute(
        "INSERT INTO explore_pool (repo_id, source, seed_rank, added_at, active) "
        "VALUES (?, ?, ?, ?, ?)",
        (rid, source, int(seed_rank) if seed_rank is not None else None,
         _utc_now_iso(), 1 if active else 0),
    )
    conn.commit()
    return {"full_name": full_name, "added": True}


def seed_pool(conn, full_names, source="seed", reset=False):
    """显式 seed:按给定顺序写入 seed_rank;reset=True 先清空池与周期状态。"""
    if reset:
        conn.execute("DELETE FROM explore_pool")
        conn.commit()
        _set_cycle(conn, 0)
        # 同时清掉"上次抽取"状态,否则同日幂等会返回旧结果
        conn.execute("DELETE FROM explore_state WHERE key = ?", (STATE_DRAW_KEY,))
        conn.commit()
    added, seen = 0, set()
    for i, name in enumerate(full_names or []):
        if not name or name in seen:
            continue
        seen.add(name)
        res = add_repo(conn, name, source=source, seed_rank=i)
        if res["added"]:
            added += 1
    return added


def reorder_pool(conn, full_names, add_missing=False):
    """显式重排:按给定顺序重写 seed_rank;未列出的保留并排在后面。返回更新条数。"""
    ordered = []
    seen = set()
    for name in full_names or []:
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)
    updated = 0
    for i, name in enumerate(ordered):
        if add_missing and not storage.get_repo(conn, name):
            add_repo(conn, name, source="reorder", seed_rank=i)
            updated += 1
            continue
        repo = storage.get_repo(conn, name)
        if not repo:
            continue
        cur = conn.execute(
            "UPDATE explore_pool SET seed_rank = ? WHERE repo_id = ?", (i, repo["id"])
        )
        updated += cur.rowcount
    # 未列出的项目排在显式列表之后,保持原有相对顺序
    listed_ids = set()
    for name in ordered:
        repo = storage.get_repo(conn, name)
        if repo:
            listed_ids.add(repo["id"])
    rest = conn.execute(
        "SELECT id, seed_rank FROM explore_pool ORDER BY "
        "CASE WHEN seed_rank IS NULL THEN 1 ELSE 0 END, seed_rank, id"
    ).fetchall()
    rank = len(ordered)
    for r in rest:
        if r["id"] in listed_ids:
            continue
        conn.execute("UPDATE explore_pool SET seed_rank = ? WHERE id = ?", (rank, r["id"]))
        rank += 1
    conn.commit()
    return updated


def remove_repo(conn, full_name):
    repo = storage.get_repo(conn, full_name)
    if not repo:
        return False
    cur = conn.execute("UPDATE explore_pool SET active = 0 WHERE repo_id = ?", (repo["id"],))
    conn.commit()
    return cur.rowcount > 0


def inject_fail_rows(conn, rows, source="gate_fail"):
    """把 gate=fail 的候选注入探索池;pass/unknown 绝不进入。返回新增条数。

    兼容旧调用;P0 起 daily 改用 inject_rows(按 trend_score 长尾注入)。
    """
    added = 0
    for r in rows or []:
        route = r.get("route") or r.get("gate_result")
        if route != "fail":
            continue
        res = add_repo(conn, r["full_name"], source=source)
        if res["added"]:
            added += 1
    return added


def inject_rows(conn, rows, source="long_tail"):
    """把给定候选行全部注入探索池(不做 gate 过滤)。返回新增条数。"""
    added = 0
    for r in rows or []:
        if not r.get("full_name"):
            continue
        res = add_repo(conn, r["full_name"], source=source)
        if res["added"]:
            added += 1
    return added


def list_pool(conn, active_only=True):
    sql = ("SELECT p.*, r.full_name, r.lang, r.lang_bucket "
           "FROM explore_pool p JOIN repos r ON r.id = p.repo_id")
    if active_only:
        sql += " WHERE p.active = 1"
    sql += " ORDER BY CASE WHEN p.seed_rank IS NULL THEN 1 ELSE 0 END, p.seed_rank, r.full_name"
    out = []
    for row in conn.execute(sql).fetchall():
        d = dict(row)
        d["active"] = bool(d["active"])
        out.append(d)
    return out


def draw(conn, date=None, n=2, seed=None, exclude=None, pref_fn=None):
    """抽取探索项:周期内轮转不重复,耗尽后进入下一周期。

    - seed=None:按 seed_rank/full_name 确定性顺序抽取(支持显式重排)。
    - seed 给定:同 date/cycle/seed 下确定性随机(测试可复现)。
    - exclude:本次不参与抽取的项目名集合(如当日 gate=pass 的熟悉项,避免混入)。
    - pref_fn:可选画像偏好函数(item)->float;提供时在 eligible 内按偏好降序优先抽取
      (仅影响排序/选择顺序,不改变轮转/耗尽语义;画像为空时不传,行为与 M2b 一致)。
    返回 list[{full_name, repo_id, seed_rank, draw_count, cycle, last_drawn_date}]。
    """
    date = _date_str(date)
    n = max(int(n), 0)
    if n == 0:
        return []
    # 幂等:同一天已抽过则直接返回上次结果,避免日报重生成时重复推进轮转
    last = _get_last_draw(conn)
    if last and last.get("date") == date:
        return last.get("items") or []
    exclude = set(exclude or [])
    active = [it for it in list_pool(conn, active_only=True) if it["full_name"] not in exclude]
    if not active:
        return []
    cycle = get_cycle(conn)
    eligible = [it for it in active if it["drawn_at_cycle"] != cycle]
    if not eligible:
        cycle += 1
        _set_cycle(conn, cycle)
        eligible = list(active)
    if pref_fn is not None:
        ordered = sorted(eligible, key=lambda it: (
            -float(pref_fn(it) or 0.0),
            1 if it["seed_rank"] is None else 0,
            it["seed_rank"] if it["seed_rank"] is not None else 0,
            it["full_name"],
        ))
    else:
        ordered = sorted(eligible, key=lambda it: (
            1 if it["seed_rank"] is None else 0,
            it["seed_rank"] if it["seed_rank"] is not None else 0,
            it["full_name"],
        ))
    if seed is not None:
        rng = random.Random(f"{seed}:{date}:{cycle}")
        ordered = list(ordered)
        rng.shuffle(ordered)
    chosen = ordered[:n]
    out = []
    for it in chosen:
        conn.execute(
            "UPDATE explore_pool SET drawn_at_cycle = ?, last_drawn_date = ?, "
            "draw_count = draw_count + 1 WHERE id = ?",
            (cycle, date, it["id"]),
        )
        out.append({
            "repo_id": it["repo_id"],
            "full_name": it["full_name"],
            "lang": it.get("lang"),
            "lang_bucket": it.get("lang_bucket"),
            "seed_rank": it["seed_rank"],
            "draw_count": int(it["draw_count"]) + 1,
            "cycle": cycle,
            "last_drawn_date": date,
            "source": it["source"],
        })
    conn.commit()
    _set_last_draw(conn, date, out)
    return out
