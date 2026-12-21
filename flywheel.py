"""飞轮(v5 ⑥):反馈驱动的关注池晋升/降级/淘汰 + 探索预算调整,可配置、可审计、幂等。

规则(默认值见 config.py,均可 --config/env 覆盖):
  - 统计窗口:flywheel_window_days(默认 30 天)内该 repo 的 labels。
  - 晋升:窗口内正向(up/star)数量 >= flywheel_promote_min_positive(默认 2),
    且负向(down) < flywheel_negative_eliminate(默认 2) → 加入关注池(source=flywheel)。
  - 淘汰:关注池 active 项目窗口内 down >= flywheel_negative_eliminate → 移出激活(保留行与历史)。
  - 降级:关注池 active 项目窗口内零互动且距最近互动(标签日期或加入日期)>= flywheel_idle_days
    (默认 14 天) → 移出激活并标注降级(保留行/备注/事件)。
  - 探索预算:每次淘汰/降级下调 1,受 [flywheel_explore_budget_min, flywheel_explore_budget_max] 约束。
  - 不静默删数据:watchlist 行保留(active=0 + note 标记),事件写入 watchlist_events 与 flywheel_events;
    重复运行幂等(状态已变/同 (repo,date,action) 事件不重复)。
  - dry_run=True 只计算摘要,不写任何表。
"""
import json
from datetime import date as date_cls, datetime, timedelta, timezone

import config
import profile as profile_mod
import storage
import watchlist

PROMOTE = "promote"
DEMOTE = "demote"
ELIMINATE = "eliminate"


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_date(value):
    if value is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date_cls):
        return value.strftime("%Y-%m-%d")
    s = str(value)[:10]
    datetime.strptime(s, "%Y-%m-%d")
    return s


def _rules(cfg):
    return {
        "window_days": int(cfg.flywheel_window_days),
        "promote_min_positive": int(cfg.flywheel_promote_min_positive),
        "negative_eliminate": int(cfg.flywheel_negative_eliminate),
        "idle_days": int(cfg.flywheel_idle_days),
        "explore_budget_min": int(cfg.flywheel_explore_budget_min),
        "explore_budget_max": int(cfg.flywheel_explore_budget_max),
        "budget_step": -1,
    }


def _add_flywheel_event(conn, repo_id, date, action, detail=None):
    exists = conn.execute(
        "SELECT id FROM flywheel_events WHERE repo_id = ? AND date = ? AND action = ?",
        (repo_id, date, action),
    ).fetchone()
    if exists:
        return False
    conn.execute(
        "INSERT INTO flywheel_events (repo_id, date, action, detail, dry_run, created_at) "
        "VALUES (?, ?, ?, ?, 0, ?)",
        (repo_id, date, action, detail, _utc_now_iso()),
    )
    conn.commit()
    return True


def list_flywheel_events(conn, date=None):
    sql = ("SELECT e.*, r.full_name FROM flywheel_events e JOIN repos r ON r.id = e.repo_id")
    params = []
    if date is not None:
        sql += " WHERE e.date = ?"
        params.append(_parse_date(date))
    sql += " ORDER BY e.date, e.id"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _window_stats(conn, date_str, window_days):
    start = (datetime.strptime(date_str, "%Y-%m-%d").date()
             - timedelta(days=int(window_days))).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT l.repo_id, l.date, l.feedback, r.full_name, r.lang "
        "FROM labels l JOIN repos r ON r.id = l.repo_id "
        "WHERE l.date >= ? AND l.date <= ? ORDER BY l.date, l.id",
        (start, date_str),
    ).fetchall()
    stats = {}
    for r in rows:
        st = stats.setdefault(r["repo_id"], {
            "repo_id": r["repo_id"], "full_name": r["full_name"], "lang": r["lang"],
            "positive": 0, "negative": 0, "last_label_date": None,
        })
        if r["feedback"] in ("up", "star"):
            st["positive"] += 1
        elif r["feedback"] == "down":
            st["negative"] += 1
        if st["last_label_date"] is None or r["date"] > st["last_label_date"]:
            st["last_label_date"] = r["date"]
    return stats, start


def evaluate(conn, date=None, cfg=None):
    """只计算飞轮计划(不写库);返回 plan dict。"""
    cfg = cfg or config.AgentConfig()
    date_str = _parse_date(date)
    today = datetime.strptime(date_str, "%Y-%m-%d").date()
    stats, start = _window_stats(conn, date_str, cfg.flywheel_window_days)
    active_rows = conn.execute(
        "SELECT w.repo_id, w.added_at, w.note, w.source, r.full_name, r.lang "
        "FROM watchlist w JOIN repos r ON r.id = w.repo_id WHERE w.active = 1 "
        "ORDER BY r.full_name"
    ).fetchall()
    active = {int(r["repo_id"]): dict(r) for r in active_rows}
    actions = []
    seen = set()

    # 1) 关注池 active 项目:负反馈淘汰 / 长期零互动降级
    for rid, w in sorted(active.items(), key=lambda kv: kv[1]["full_name"]):
        st = stats.get(rid) or {"positive": 0, "negative": 0, "last_label_date": None}
        if st["negative"] >= cfg.flywheel_negative_eliminate:
            actions.append({
                "action": ELIMINATE, "repo_id": rid, "full_name": w["full_name"],
                "lang": w["lang"], "positive": st["positive"], "negative": st["negative"],
                "reason": f"negative={st['negative']}>={cfg.flywheel_negative_eliminate} "
                          f"in {cfg.flywheel_window_days}d",
            })
            seen.add(rid)
            continue
        added_date = str(w.get("added_at") or "")[:10]
        last_dates = [d for d in (st["last_label_date"], added_date) if d]
        last = max(last_dates) if last_dates else date_str
        try:
            idle_days = (today - datetime.strptime(last, "%Y-%m-%d").date()).days
        except ValueError:
            idle_days = 0
        if st["positive"] + st["negative"] == 0 and idle_days >= cfg.flywheel_idle_days:
            actions.append({
                "action": DEMOTE, "repo_id": rid, "full_name": w["full_name"],
                "lang": w["lang"], "positive": 0, "negative": 0, "idle_days": idle_days,
                "reason": f"idle_days={idle_days}>={cfg.flywheel_idle_days} (window no interaction)",
            })
            seen.add(rid)

    # 2) 非 active 项目:正向反馈达到门槛 → 晋升
    for rid, st in sorted(stats.items(), key=lambda kv: kv[1]["full_name"]):
        if rid in active or rid in seen:
            continue
        if (st["positive"] >= cfg.flywheel_promote_min_positive
                and st["negative"] < cfg.flywheel_negative_eliminate):
            actions.append({
                "action": PROMOTE, "repo_id": rid, "full_name": st["full_name"],
                "lang": st["lang"], "positive": st["positive"], "negative": st["negative"],
                "reason": f"positive={st['positive']}>={cfg.flywheel_promote_min_positive}, "
                          f"negative={st['negative']}<{cfg.flywheel_negative_eliminate} "
                          f"in {cfg.flywheel_window_days}d",
            })

    prof = profile_mod.get_profile(conn)
    budget_before = (int(prof["explore_budget"]) if prof and prof.get("explore_budget") is not None
                     else int(cfg.explore_budget_default))
    delta = -len([a for a in actions if a["action"] in (ELIMINATE, DEMOTE)])
    budget_after = max(int(cfg.flywheel_explore_budget_min),
                       min(int(cfg.flywheel_explore_budget_max), budget_before + delta))
    return {
        "date": date_str,
        "dry_run": True,
        "window_start": start,
        "rules": _rules(cfg),
        "counts": {
            "promote": sum(1 for a in actions if a["action"] == PROMOTE),
            "demote": sum(1 for a in actions if a["action"] == DEMOTE),
            "eliminate": sum(1 for a in actions if a["action"] == ELIMINATE),
            "active_watchlist": len(active),
            "labeled_repos_in_window": len(stats),
        },
        "actions": actions,
        "budget": {"before": budget_before, "delta": delta, "after": budget_after,
                   "bounds": [int(cfg.flywheel_explore_budget_min),
                              int(cfg.flywheel_explore_budget_max)]},
    }


def _append_note_marker(conn, repo_id, marker):
    row = conn.execute("SELECT note FROM watchlist WHERE repo_id = ?", (repo_id,)).fetchone()
    if not row:
        return
    note = row["note"] or ""
    if marker in note:
        return
    new_note = (note + " | " if note else "") + marker
    conn.execute("UPDATE watchlist SET note = ? WHERE repo_id = ?", (new_note, repo_id))
    conn.commit()


def apply_plan(conn, plan, cfg=None):
    """执行 plan 中的动作(幂等);返回带执行结果的 plan。"""
    cfg = cfg or config.AgentConfig()
    date_str = plan["date"]
    executed = []
    for act in plan["actions"]:
        rid, name, action = act["repo_id"], act["full_name"], act["action"]
        if action == PROMOTE:
            res = watchlist.add(
                conn, name, date=date_str, source="flywheel",
                note=f"flywheel:promote {act['reason']} (window={plan['rules']['window_days']}d)")
            ev = _add_flywheel_event(conn, rid, date_str, PROMOTE, act["reason"])
            executed.append({**act, "watchlist_action": res["action"], "event_added": ev})
        elif action in (DEMOTE, ELIMINATE):
            label = "eliminate" if action == ELIMINATE else "demote"
            res = watchlist.remove(conn, name, date=date_str,
                                   detail=f"flywheel:{label} {act['reason']}")
            if res["action"] == "removed":
                _append_note_marker(conn, rid, f"[flywheel {label} {date_str}] {act['reason']}")
                ev = _add_flywheel_event(conn, rid, date_str, action, act["reason"])
            else:
                ev = False
            executed.append({**act, "watchlist_action": res["action"], "event_added": ev})
    delta = plan["budget"]["delta"]
    budget_result = None
    if delta:
        budget_result = profile_mod.adjust_explore_budget(
            conn, delta, cfg=cfg,
            reason=f"flywheel {date_str}: demote/eliminate={-delta}")
    # 画像随关注池/反馈变化刷新(保留飞轮调整量)
    prof = profile_mod.rebuild_profile(conn, cfg=cfg, source="derived")
    out = dict(plan)
    out["dry_run"] = False
    out["executed"] = executed
    out["budget_result"] = budget_result
    out["explore_budget_after"] = prof.get("explore_budget")
    return out


def run(conn, date=None, cfg=None, dry_run=False):
    """飞轮入口:dry_run 只返回摘要;否则执行并返回结果。"""
    cfg = cfg or config.AgentConfig()
    plan = evaluate(conn, date=date, cfg=cfg)
    if dry_run:
        plan["dry_run"] = True
        return plan
    return apply_plan(conn, plan, cfg=cfg)


def format_summary(result):
    lines = []
    mode = "dry-run" if result.get("dry_run") else "applied"
    r = result.get("rules") or {}
    lines.append(
        f"飞轮({mode}): date={result.get('date')} window={r.get('window_days')}d "
        f"promote_min_positive={r.get('promote_min_positive')} "
        f"negative_eliminate={r.get('negative_eliminate')} idle_days={r.get('idle_days')}")
    actions = result.get("actions") or []
    if not actions:
        lines.append("  (无动作)")
    for a in actions:
        extra = ""
        if a.get("idle_days") is not None:
            extra = f" idle_days={a['idle_days']}"
        lines.append(f"  {a['action']}: {a['full_name']} positive={a.get('positive')} "
                     f"negative={a.get('negative')}{extra} — {a.get('reason')}")
    b = result.get("budget") or {}
    lines.append(f"  探索预算: {b.get('before')} -> {result.get('explore_budget_after', b.get('after'))} "
                 f"(delta={b.get('delta')}, bounds={b.get('bounds')})")
    return "\n".join(lines)
