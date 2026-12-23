"""调度(v5 ①):每日任务 + 每周日任务;可配置时间、due 判断、幂等防重、日志、--run-now/--loop。

任务:
  - daily(默认 09:00 本地时间):每日抓取/评分 + daily 报告;随后触发飞轮(flywheel)。
      * cfg.offline → 明确标记的 offline fixture + mock LLM 全链路(需文件 DB)
      * 有 GH_TOKEN → 真实抓取路径
      * 无 GH_TOKEN → 优雅降级:不联网、不伪造;仅当 DB 已有当日 scores 时生成 daily,
        否则记录 degraded_no_token_no_data;LLM 无 key 时由 daily_report 记为 unavailable。
  - weekly(默认周日 sun 10:00 本地时间):weekly 周报 + 飞轮 + 离线校准(calibrate,不自动启用)。
  - 幂等/防重:profiles 表记录 scheduler:last_daily(date) / scheduler:last_weekly(week);
    同日/同周已执行则跳过。每个任务写 runs 表(mode=scheduler:<task>)与 logs/scheduler.log。
  - 测试使用假时钟(传入 now)与临时 DB,不真实等待;--loop 仅真实运行使用。
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import calibration
import config
import daily_report
import flywheel
import llm
import notify
import offline
import storage
import weekly

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SEED_PATH = os.path.join(BASE_DIR, "market_signal_seed.json")
WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
STATE_DAILY_KEY = "scheduler:last_daily"
STATE_WEEKLY_KEY = "scheduler:last_weekly"
TASKS = ("daily", "weekly", "flywheel", "calibrate")


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_hhmm(value):
    try:
        h, m = str(value).split(":")
        h, m = int(h), int(m)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
        return h, m
    except (TypeError, ValueError):
        raise ValueError(f"时间需要 HH:MM,得到 {value!r}")


def parse_weekday(value):
    s = str(value or "").strip().lower()
    if s in WEEKDAYS:
        return WEEKDAYS[s]
    raise ValueError(f"星期需要 mon..sun,得到 {value!r}")


def resolve_log_path(cfg, log_path=None):
    p = log_path or getattr(cfg, "scheduler_log_path", None) or config.DEFAULT_SCHEDULER_LOG_PATH
    if not os.path.isabs(p):
        p = os.path.join(BASE_DIR, p)
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return p


def log_line(cfg, message, log_path=None):
    path = resolve_log_path(cfg, log_path)
    line = f"[{_utc_now_iso()}] {message}"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return line


def daily_state(conn):
    val = storage.get_profile(conn, STATE_DAILY_KEY)
    return val if isinstance(val, dict) else {}


def weekly_state(conn):
    val = storage.get_profile(conn, STATE_WEEKLY_KEY)
    return val if isinstance(val, dict) else {}


def daily_due(conn, now, cfg):
    date = now.strftime("%Y-%m-%d")
    last = daily_state(conn)
    if last.get("date") == date:
        return False, f"already_ran:{date}"
    h, m = parse_hhmm(cfg.scheduler_daily_time)
    if (now.hour, now.minute) < (h, m):
        return False, f"before_time:{cfg.scheduler_daily_time}"
    return True, "due"


def weekly_due(conn, now, cfg):
    wk = weekly.week_key(now.date())
    last = weekly_state(conn)
    if last.get("week") == wk:
        return False, f"already_ran:{wk}"
    if now.weekday() != parse_weekday(cfg.scheduler_weekly_day):
        return False, f"not_weekday:{cfg.scheduler_weekly_day}"
    h, m = parse_hhmm(cfg.scheduler_weekly_time)
    if (now.hour, now.minute) < (h, m):
        return False, f"before_time:{cfg.scheduler_weekly_time}"
    return True, "due"


def _load_seed():
    with open(DEFAULT_SEED_PATH, encoding="utf-8") as f:
        return json.load(f)


def _record(conn, cfg, now, task, status, detail, log_path=None):
    started = _utc_now_iso()
    finished = _utc_now_iso()
    storage.record_run(conn, started, finished, f"scheduler:{task}", status, detail)
    line = log_line(cfg, f"task={task} status={status} "
                         f"now={now.isoformat()} detail={json.dumps(detail, ensure_ascii=False)}",
                    log_path)
    return {"task": task, "status": status, "detail": detail, "log": line}


def _push_daily(conn, date, cfg, log_path=None):
    """日报生成后推送摘要(未配置通知渠道则静默跳过)。"""
    report = storage.get_daily_report(conn, date)
    if not report:
        return None
    notifier = notify.get_notifier()
    if not notifier.available():
        log_line(cfg, f"通知跳过: {notifier.name} 未配置", log_path)
        return None
    title, content = notify.build_daily_digest(report)
    try:
        result = notifier.send(title, content)
    except Exception as e:
        # 推送失败(网络/超时/非 JSON 响应)不能拖垮日报任务:如实记录,任务本身仍算成功
        result = {"ok": False, "channel": notifier.name, "error": f"{type(e).__name__}: {e}"}
    log_line(cfg, f"通知发送(channel={notifier.name}): {json.dumps(result, ensure_ascii=False)}", log_path)
    return result


def _push_weekly(conn, week, cfg, log_path=None):
    report = storage.get_weekly_report(conn, week)
    if not report:
        return None
    notifier = notify.get_notifier()
    if not notifier.available():
        log_line(cfg, f"通知跳过: {notifier.name} 未配置", log_path)
        return None
    title, content = notify.build_weekly_digest(report)
    try:
        result = notifier.send(title, content)
    except Exception as e:
        result = {"ok": False, "channel": notifier.name, "error": f"{type(e).__name__}: {e}"}
    log_line(cfg, f"通知发送(channel={notifier.name}): {json.dumps(result, ensure_ascii=False)}", log_path)
    return result


def _mark_daily(conn, now, status, detail):
    storage.set_profile(conn, STATE_DAILY_KEY, {
        "date": now.strftime("%Y-%m-%d"), "ran_at": _utc_now_iso(),
        "status": status, "detail": detail,
    })


def _mark_weekly(conn, now, status, detail):
    storage.set_profile(conn, STATE_WEEKLY_KEY, {
        "week": weekly.week_key(now.date()), "ran_at": _utc_now_iso(),
        "status": status, "detail": detail,
    })


def run_daily_task(conn, db_path, now, cfg, log_path=None, offline_runner=None):
    """执行每日任务;无 token/LLM key 时优雅降级并如实记录。"""
    date = now.strftime("%Y-%m-%d")
    token = os.environ.get("GH_TOKEN")
    if cfg.offline:
        if db_path == ":memory:":
            status = "degraded_offline_memory_db"
            detail = {"reason": "offline 调度需要文件 DB(:memory: 无法跨连接复用); 未执行"}
        else:
            prev_db = cfg.db_path
            cfg.db_path = db_path
            try:
                runner = offline_runner or offline.run_offline
                rc = runner(cfg, now, seed_data=_load_seed())
                status = "ok_offline_fixture" if rc == 0 else "error"
                detail = {
                    "offline_fixture": True, "llm": "mock", "rc": rc,
                    "note": "调度 offline 模式使用 fixture + mock LLM(非真实数据/非真实 LLM)",
                }
            except Exception as e:
                status = "error"
                detail = {"error": f"{type(e).__name__}: {e}"}
            finally:
                cfg.db_path = prev_db
    elif token:
        try:
            import main as main_mod
            prev_db = cfg.db_path
            cfg.db_path = db_path
            try:
                rc = main_mod._run_real(cfg, now)
            finally:
                cfg.db_path = prev_db
            status = "ok" if rc == 0 else "error"
            detail = {"token": True, "rc": rc,
                      "note": "真实 GitHub 抓取路径(GH_TOKEN 已配置)"}
            if rc == 0:
                rows = daily_report.load_rows_for_date(conn, date)
                if rows:
                    report = daily_report.generate_daily(
                        conn, date, cfg=cfg, report_dir=cfg.report_dir,
                        mock_llm=False)
                    detail.update({
                        "daily_replayed": report.get("replayed"),
                        "llm_status": report.get("llm_status"),
                        "stats": report.get("stats"),
                        "daily_files": report.get("files"),
                    })
                else:
                    detail["daily"] = "no_data_no_report"
        except Exception as e:
            status = "error"
            detail = {"error": f"{type(e).__name__}: {e}"}
    else:
        provider = llm.get_provider(env=os.environ, mock=False, cfg=cfg)
        llm_state = llm.llm_status(provider)
        rows = daily_report.load_rows_for_date(conn, date)
        if not rows:
            status = "degraded_no_token_no_data"
            detail = {
                "reason": ("GH_TOKEN 未设置: 跳过实时 GitHub 抓取(不联网/不伪造); "
                           "当日 DB 无 scores,未生成 daily"),
                "llm_status": llm_state,
            }
        else:
            try:
                report = daily_report.generate_daily(
                    conn, date, cfg=cfg, provider=None, report_dir=cfg.report_dir, mock_llm=False)
                status = "degraded_no_token"
                detail = {
                    "reason": ("GH_TOKEN 未设置: 跳过实时 GitHub 抓取(不联网/不伪造),"
                               "仅基于 DB 已有 scores 生成 daily"),
                    "daily_replayed": report.get("replayed"),
                    "llm_status": report.get("llm_status"),
                    "stats": report.get("stats"),
                }
            except Exception as e:
                status = "error"
                detail = {"error": f"{type(e).__name__}: {e}"}
    _mark_daily(conn, now, status, detail)
    _push_daily(conn, date, cfg, log_path)
    return _record(conn, cfg, now, "daily", status, detail, log_path)


def run_weekly_task(conn, db_path, now, cfg, log_path=None):
    date = now.strftime("%Y-%m-%d")
    try:
        rep = weekly.generate_weekly(conn, date, cfg=cfg, report_dir=cfg.report_dir)
        repos = (rep.get("stats") or {}).get("repos", 0)
        status = "ok" if repos else "ok_empty"
        detail = {"week": rep.get("week"), "replayed": rep.get("replayed"),
                  "stats": rep.get("stats"), "llm_status": rep.get("llm_status"),
                  "momentum_source": (rep.get("momentum") or {}).get("source")}
    except Exception as e:
        status = "error"
        detail = {"error": f"{type(e).__name__}: {e}"}
    _mark_weekly(conn, now, status, detail)
    _push_weekly(conn, weekly.week_key(now.date()), cfg, log_path)
    return _record(conn, cfg, now, "weekly", status, detail, log_path)


def run_flywheel_task(conn, db_path, now, cfg, log_path=None):
    date = now.strftime("%Y-%m-%d")
    try:
        res = flywheel.run(conn, date=date, cfg=cfg, dry_run=False)
        status = "ok"
        detail = {
            "counts": res.get("counts"), "budget": res.get("budget"),
            "explore_budget_after": res.get("explore_budget_after"),
            "actions": [{"action": a["action"], "full_name": a["full_name"]}
                        for a in res.get("actions") or []],
        }
    except Exception as e:
        status = "error"
        detail = {"error": f"{type(e).__name__}: {e}"}
    return _record(conn, cfg, now, "flywheel", status, detail, log_path)


def run_calibrate_task(conn, db_path, now, cfg, log_path=None):
    try:
        cal = calibration.calibrate(conn, cfg=cfg)
        status = cal.get("status") or "pending"
        detail = {
            "status": cal.get("status"), "version": cal.get("version"),
            "sample_count": cal.get("sample_count"), "min_samples": cal.get("min_samples"),
            "enabled": cal.get("enabled"), "pending_reason": cal.get("pending_reason"),
            "note": "校准不自动启用; 需显式 --calibrate-enable",
        }
    except Exception as e:
        status = "error"
        detail = {"error": f"{type(e).__name__}: {e}"}
    return _record(conn, cfg, now, "calibrate", status, detail, log_path)


def _run_task(task, conn, db_path, now, cfg, log_path, offline_runner=None):
    if task == "daily":
        return run_daily_task(conn, db_path, now, cfg, log_path, offline_runner)
    if task == "weekly":
        return run_weekly_task(conn, db_path, now, cfg, log_path)
    if task == "flywheel":
        return run_flywheel_task(conn, db_path, now, cfg, log_path)
    if task == "calibrate":
        return run_calibrate_task(conn, db_path, now, cfg, log_path)
    raise ValueError(f"未知任务: {task}")


def run_due(db_path, now=None, cfg=None, log_path=None, offline_runner=None):
    """检查 due 并执行到期任务(每日任务触发飞轮;每周任务触发飞轮+校准)。"""
    cfg = cfg or config.AgentConfig()
    now = now or datetime.now()
    conn = storage.connect(db_path)
    storage.init_db(conn)
    results = []
    flywheel_done = False
    try:
        due, reason = daily_due(conn, now, cfg)
        if due:
            results.append(run_daily_task(conn, db_path, now, cfg, log_path, offline_runner))
            results.append(run_flywheel_task(conn, db_path, now, cfg, log_path))
            flywheel_done = True
        else:
            results.append({"task": "daily", "status": "skipped", "reason": reason})
        due_w, reason_w = weekly_due(conn, now, cfg)
        if due_w:
            results.append(run_weekly_task(conn, db_path, now, cfg, log_path))
            if not flywheel_done:
                results.append(run_flywheel_task(conn, db_path, now, cfg, log_path))
                flywheel_done = True
            else:
                results.append({"task": "flywheel", "status": "skipped",
                                "reason": "already_ran_in_batch"})
            results.append(run_calibrate_task(conn, db_path, now, cfg, log_path))
        else:
            results.append({"task": "weekly", "status": "skipped", "reason": reason_w})
        return {"now": now.isoformat(), "mode": "run_due", "results": results}
    finally:
        conn.close()


def run_now(db_path, now=None, cfg=None, tasks=None, log_path=None, offline_runner=None):
    """一次性立即执行指定任务(默认全部),不受时间/due 限制;仍写状态与日志。"""
    cfg = cfg or config.AgentConfig()
    now = now or datetime.now()
    wanted = [t for t in TASKS if not tasks or t in tasks]
    conn = storage.connect(db_path)
    storage.init_db(conn)
    results = []
    try:
        for task in wanted:
            results.append(_run_task(task, conn, db_path, now, cfg, log_path, offline_runner))
        return {"now": now.isoformat(), "mode": "run_now", "results": results}
    finally:
        conn.close()


def status(db_path, now=None, cfg=None):
    cfg = cfg or config.AgentConfig()
    now = now or datetime.now()
    conn = storage.connect(db_path)
    storage.init_db(conn)
    try:
        d_due, d_reason = daily_due(conn, now, cfg)
        w_due, w_reason = weekly_due(conn, now, cfg)
        return {
            "now": now.isoformat(),
            "config": {
                "daily_time": cfg.scheduler_daily_time,
                "weekly_day": cfg.scheduler_weekly_day,
                "weekly_time": cfg.scheduler_weekly_time,
                "log_path": resolve_log_path(cfg),
            },
            "daily": {"due": d_due, "reason": d_reason, "last": daily_state(conn)},
            "weekly": {"due": w_due, "reason": w_reason, "last": weekly_state(conn)},
        }
    finally:
        conn.close()


def loop(db_path, cfg=None, interval=None, log_path=None, now_fn=None, max_iterations=None):
    """真实轮询模式:每隔 interval 秒调用 run_due。测试请用假时钟直接测 run_due。"""
    cfg = cfg or config.AgentConfig()
    interval = int(interval or cfg.scheduler_poll_seconds)
    iterations = 0
    while True:
        now = now_fn() if now_fn else datetime.now()
        res = run_due(db_path, now=now, cfg=cfg, log_path=log_path)
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            return res
        time.sleep(interval)


def format_result(result):
    lines = [f"调度({result.get('mode')}) now={result.get('now')}"]
    for r in result.get("results") or []:
        if r.get("status") == "skipped":
            lines.append(f"  {r['task']}: skipped ({r.get('reason')})")
        else:
            detail = r.get("detail") or {}
            summary = {k: detail[k] for k in ("reason", "version", "sample_count", "counts",
                                              "budget", "stats", "llm_status", "rc")
                       if k in detail}
            lines.append(f"  {r['task']}: {r.get('status')} "
                         + (json.dumps(summary, ensure_ascii=False) if summary else ""))
    return "\n".join(lines)


def build_parser():
    ap = argparse.ArgumentParser(description="GitHub 趋势 Agent 调度(v5 ①)")
    ap.add_argument("--db", default=None, help="SQLite 路径(默认 data/trend_agent.db 或 TREND_AGENT_DB)")
    ap.add_argument("--config", default=None, help="JSON 配置文件路径")
    ap.add_argument("--now", default=None, help="假时钟/指定时间 ISO(如 2026-12-21T09:05:00);默认当前本地时间")
    ap.add_argument("--run-due", action="store_true", help="检查 due 并执行到期任务(一次性)")
    ap.add_argument("--run-now", action="store_true", help="立即执行任务(一次性,忽略 due)")
    ap.add_argument("--task", action="append", choices=list(TASKS), default=None,
                    help="配合 --run-now:只执行指定任务(可重复)")
    ap.add_argument("--loop", action="store_true", help="轮询运行(--interval 秒)")
    ap.add_argument("--interval", type=int, default=None, help="--loop 轮询间隔秒(默认 scheduler_poll_seconds)")
    ap.add_argument("--status", action="store_true", help="显示调度状态与 due 判断")
    ap.add_argument("--offline", action="store_true", help="daily 任务使用 offline fixture + mock LLM(明确标记)")
    ap.add_argument("--report-dir", default=None, help="报告输出目录")
    ap.add_argument("--log-path", default=None, help="调度日志路径(默认 logs/scheduler.log)")
    return ap


def _parse_now(value):
    if not value:
        return datetime.now()
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"--now 需要 ISO 时间,得到 {value!r}")


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        cfg = config.load_config(args.config)
        now = _parse_now(args.now)
    except (OSError, ValueError) as e:
        print(f"配置/时间错误: {e}", file=sys.stderr)
        return 2
    if args.offline:
        cfg.offline = True
    if args.report_dir:
        cfg.report_dir = args.report_dir
    db_path = storage.resolve_db_path(args.db)
    try:
        if args.status:
            st = status(db_path, now=now, cfg=cfg)
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        if args.run_due:
            print(format_result(run_due(db_path, now=now, cfg=cfg, log_path=args.log_path)))
            return 0
        if args.run_now:
            print(format_result(run_now(db_path, now=now, cfg=cfg, tasks=args.task,
                                        log_path=args.log_path)))
            return 0
        if args.loop:
            try:
                loop(db_path, cfg=cfg, interval=args.interval, log_path=args.log_path)
            except KeyboardInterrupt:
                print("调度 loop 已停止")
            return 0
    except ValueError as e:
        print(f"调度错误: {e}", file=sys.stderr)
        return 2
    st = status(db_path, now=now, cfg=cfg)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
