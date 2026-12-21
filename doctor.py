"""--doctor 就绪检查:环境/凭据/数据源/DB/调度状态,绝不打印任何密钥。"""
import os
from datetime import datetime, timezone

import adapters
import github_api
import llm
import storage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def collect_report(cfg, env=None, now=None):
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    report = {"gh": {}, "llm": {}, "adoption": {}, "db": {}, "scheduler": {}}

    # GitHub token + rate limit(不打印 token)
    token = env.get("GH_TOKEN")
    report["gh"]["token"] = "configured" if token else "missing"
    try:
        res = github_api.gh_rate_limit(token)
        report["gh"]["rate_limit"] = {
            "core": {k: res.get("core", {}).get(k) for k in ("limit", "remaining", "reset")},
            "search": {k: res.get("search", {}).get(k) for k in ("limit", "remaining", "reset")},
        }
    except Exception as e:
        report["gh"]["rate_limit"] = {"error": f"{type(e).__name__}: {e}"}

    # LLM providers(不打印 key)
    provider = llm.get_provider(cfg=cfg, env=env)
    report["llm"]["status"] = llm.llm_status(provider)
    report["llm"]["provider"] = provider.name
    if provider.name == "registry":
        endpoints = []
        for ref, (p, model) in getattr(provider, "endpoints", {}).items():
            endpoints.append({
                "ref": ref, "model": model,
                "available": p.available(),
                "base_url": getattr(p, "api_base", ""),
                "spec": getattr(p, "spec_name", p.name),
            })
        report["llm"]["endpoints"] = endpoints
    else:
        report["llm"]["cheap_model"] = getattr(provider, "cheap_model", None)
        report["llm"]["strong_model"] = getattr(provider, "strong_model", None)
        report["llm"]["available"] = provider.available()

    # adoption 数据源
    adapter = adapters.get_dependents_adapter(env=env)
    report["adoption"] = {"name": adapter.name, "configured": adapter.configured()}

    # DB
    db_path = storage.resolve_db_path(getattr(cfg, "db_path", None) or None)
    report["db"]["path"] = db_path
    try:
        conn = storage.connect(db_path)
        storage.init_db(conn)
        try:
            report["db"]["tables"] = {
                "repos": _count(conn, "repos"),
                "scores": _count(conn, "scores"),
                "market_signals": _count(conn, "market_signal_table"),
                "labels": _count(conn, "labels"),
            }
        finally:
            conn.close()
        report["db"]["status"] = "ok"
    except Exception as e:
        report["db"]["status"] = "error"
        report["db"]["error"] = f"{type(e).__name__}: {e}"

    # scheduler
    report["scheduler"] = {
        "daily_time": getattr(cfg, "scheduler_daily_time", None),
        "weekly_day": getattr(cfg, "scheduler_weekly_day", None),
        "weekly_time": getattr(cfg, "scheduler_weekly_time", None),
        "script_present": os.path.exists(os.path.join(BASE_DIR, "windows_scheduler_register.ps1")),
    }
    return report


def print_report(report):
    gh = report.get("gh") or {}
    print("[GitHub]")
    print(f"  token: {gh.get('token')}")
    rl = gh.get("rate_limit") or {}
    if "error" in rl:
        print(f"  rate_limit: {rl.get('error')}")
    else:
        core = rl.get("core") or {}
        search = rl.get("search") or {}
        print(f"  core:   remaining={core.get('remaining')}/{core.get('limit')} reset={core.get('reset')}")
        print(f"  search: remaining={search.get('remaining')}/{search.get('limit')} reset={search.get('reset')}")

    llm_ = report.get("llm") or {}
    print("[LLM]")
    print(f"  status: {llm_.get('status')} provider={llm_.get('provider')}")
    for ep in llm_.get("endpoints") or []:
        print(f"  - {ep.get('ref')} spec={ep.get('spec')} available={ep.get('available')} base={ep.get('base_url')}")
    if not llm_.get("endpoints"):
        print(f"  cheap={llm_.get('cheap_model')} strong={llm_.get('strong_model')} available={llm_.get('available')}")

    adoption = report.get("adoption") or {}
    print("[Adoption]")
    print(f"  adapter={adoption.get('name')} configured={adoption.get('configured')}")

    db = report.get("db") or {}
    print("[DB]")
    print(f"  path={db.get('path')} status={db.get('status')}")
    if db.get("tables"):
        tables = db["tables"]
        print(f"  repos={tables.get('repos')} scores={tables.get('scores')} "
              f"market_signals={tables.get('market_signals')} labels={tables.get('labels')}")
    if db.get("error"):
        print(f"  error={db.get('error')}")

    sched = report.get("scheduler") or {}
    print("[Scheduler]")
    print(f"  daily={sched.get('daily_time')} weekly={sched.get('weekly_day')}@{sched.get('weekly_time')} "
          f"script_present={sched.get('script_present')}")


def exit_code(report):
    gh = report.get("gh") or {}
    llm_ = report.get("llm") or {}
    db = report.get("db") or {}
    critical = gh.get("token") != "configured" and llm_.get("status") == "unavailable"
    if critical:
        return 1
    if db.get("status") != "ok":
        return 1
    return 0


def run_doctor(cfg, env=None):
    report = collect_report(cfg, env=env)
    print_report(report)
    return exit_code(report)
