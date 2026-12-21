"""离线端到端链路(fixture):T0 → Tier1 → Tier2 → trend_score → gate → daily/weekly 输出/落库。

M2b:使用确定性 mock LLM(明确标记 mock,不冒充真实 LLM)跑通两级评判、缓存、探索池、
最小关注池、daily 四栏与 weekly 周报,报告文件落盘;不联网。
"""
import json
import os
from datetime import datetime, timedelta, timezone

import anchors
import buckets
import calibration
import daily_report
import llm
import metrics
import offline_fixtures
import output
import pipeline
import scoring
import storage
import tiers
import watchlist
import weekly

DEFAULT_SEED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")


def _load_seed(seed_data=None, seed_path=None):
    if seed_data is not None:
        return seed_data
    with open(seed_path or DEFAULT_SEED_PATH, encoding="utf-8") as f:
        return json.load(f)


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]


def run_offline(cfg, now, seed_data=None, seed_path=None):
    fx = offline_fixtures.build(now)
    db_path = storage.resolve_db_path(cfg.db_path or None)
    started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn = storage.connect(db_path)
    storage.init_db(conn)
    try:
        market, seeded = anchors.ensure_seed_loaded(conn, seed_path=seed_path or DEFAULT_SEED_PATH,
                                                    seed_data=_load_seed(seed_data, seed_path))
        print(f"市场信号: {'已从 seed 导入' if seeded else '从 DB 读取'} {len(market)} 条")

        # ---- Tier0:fixture 搜索样本 → 过滤/去重 → 桶配额选择 ----
        items = fx["t0_items"]
        print(f"T0 fixture: 原始 {len(items)} 条(含 fork/awesome 与重复样本)")
        filtered, seen = [], set()
        for it in items:
            if tiers.is_excluded(it) or it["full_name"] in seen:
                continue
            seen.add(it["full_name"])
            filtered.append(it)
        print(f"T0 fixture 过滤后候选: {len(filtered)} 个; 语言桶计数={tiers.bucket_counts(filtered)}")
        selected = tiers.select_candidates(filtered, cfg.top_n, now)
        shortfalls = tiers.quota_shortfalls(selected)
        print(f"T0 桶配额选择: {len(selected)} 个"
              + (f"; 配额未满={shortfalls}" if shortfalls else "; 每语言桶≥2 满足"))

        # ---- Tier1:fixture 元数据 ----
        names = [c["full_name"] for c in selected]
        rows = [fx["tier1_by_name"][n] for n in names if n in fx["tier1_by_name"]]
        print(f"Tier1 fixture: 成功 {len(rows)} 个(缺失 {len(names) - len(rows)} 个)")

        # ---- Tier2:fixture 深挖 ----
        tier2_map = {}
        if not cfg.skip_tier2:
            limit = min(len(rows), cfg.tier2_n)
            tier2_map = {r["full_name"]: fx["tier2_by_name"][r["full_name"]]
                         for r in rows[:limit] if r["full_name"] in fx["tier2_by_name"]}
            missing_counts = {}
            for d in tier2_map.values():
                for f in d.get("missing", []):
                    missing_counts[f] = missing_counts.get(f, 0) + 1
            sources = sorted({d.get("dependents_source") for d in tier2_map.values()})
            print(f"Tier2 fixture: {len(tier2_map)} 个 repo; dependents 来源={sources}; "
                  f"缺失字段计数={missing_counts}")
        else:
            print("Tier2 fixture: 已跳过(--skip-tier2)")

        # ---- 快照落库:今日 Tier1 snapshot + 历史快照(fixture) ----
        date = now.strftime("%Y-%m-%d")
        pipeline.record_tier1(conn, rows, now, tier2_by_name=tier2_map)
        for name, hist in fx["history"].items():
            repo = storage.get_repo(conn, name)
            if not repo:
                continue
            for offset in (30, 7, 3):
                if offset in hist:
                    sdate = (now - timedelta(days=offset)).strftime("%Y-%m-%d")
                    h = hist[offset]
                    storage.write_snapshot(conn, repo["id"], sdate, stars=h.get("stars"),
                                           tier2={"dependents": h.get("dependents"),
                                                  "downloads": h.get("downloads")})
        histories = pipeline.load_histories(conn, rows, now)
        for r in rows:
            r["tier2"] = tier2_map.get(r["full_name"])
            r["history"] = histories.get(r["full_name"], {})
            r["metrics"] = metrics.compute_velocity_metrics(r.get("stargazers_count") or 0,
                                                            r["history"])
        n30 = sum(1 for r in rows if (r.get("metrics") or {}).get("v30") is not None)
        print(f"快照: 今日 {len(rows)} 条 + 历史快照; 有30d历史={n30} 冷启动代理={len(rows) - n30}")

        # ---- trend_score(校准仅显式启用时使用校准权重;否则 v5 基线) ----
        cal_settings = calibration.active_settings(conn)
        scored = scoring.trend_score(
            rows, now, weights=cal_settings["trend_weights"] if cal_settings["enabled"] else None)
        print(f"trend_score: {len(scored)} 条(v5 完整公式; 代理标记={sum(1 for r in scored if r['is_proxy'])} 条; "
              f"weights_version={cal_settings['version']} enabled={cal_settings['enabled']})")

        # ---- 旧版三栏输出(保留兼容输出并填充 route/gate_detail;gate/score 口径不变) ----
        output.daily(scored, market, now, config=cfg)

        # ---- 落库:scores / repos 汇总(gate_result/trend_score) ----
        for r in scored:
            repo = storage.get_repo(conn, r["full_name"])
            storage.upsert_repo(conn, {"full_name": r["full_name"],
                                       "trend_score": r["trend_score"],
                                       "gate_result": r["route"]})
            storage.write_score(conn, repo["id"], date, r)

        # ---- M2b:关注池 fixture(明确标记 offline_fixture,非真实用户反馈) ----
        wl_added = None
        if not watchlist.list_watchlist(conn):
            wl_added = watchlist.add(conn, "legacy/php-cms", date=date,
                                     note="offline fixture watchlist(非真实用户反馈)",
                                     source="offline_fixture")
            print(f"关注池 fixture: {wl_added['action']} legacy/php-cms(source=offline_fixture)")

        # ---- M2b:daily(v5 四栏 + mock LLM 两级评判 + 缓存 + 探索池) ----
        mock_provider = llm.get_provider(env={}, mock=True, cfg=cfg)
        daily = daily_report.generate_daily(conn, date, cfg=cfg, provider=mock_provider,
                                            market=market, report_dir=cfg.report_dir)
        daily_report.print_daily_report(daily)

        # ---- M2b:weekly(top10 + 主题 + 动量) ----
        weekly_rep = weekly.generate_weekly(conn, now, cfg=cfg, report_dir=cfg.report_dir)
        weekly.print_weekly_report(weekly_rep)

        summary = {
            "repos": len(scored),
            "unknown": sum(1 for r in scored if r["route"] == "unknown"),
            "pass": sum(1 for r in scored if r["route"] == "pass"),
            "fail": sum(1 for r in scored if r["route"] == "fail"),
            "proxy": sum(1 for r in scored if r["is_proxy"]),
            "llm_status": daily.get("llm_status"),
            "llm_cache": _count(conn, "llm_cache"),
            "llm_judgments": _count(conn, "llm_judgments"),
            "explore_pool": _count(conn, "explore_pool"),
            "watchlist": _count(conn, "watchlist"),
            "daily_replayed": daily.get("replayed"),
            "weekly_replayed": weekly_rep.get("replayed"),
            "report_files": {
                "daily": daily.get("files"),
                "weekly": weekly_rep.get("files"),
            },
        }
        finished_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        storage.record_run(conn, started_at, finished_at, "offline", "ok", summary)
        print(f"落库({db_path}): repos={_count(conn, 'repos')} snapshots={_count(conn, 'snapshots')} "
              f"scores={_count(conn, 'scores')} picks={_count(conn, 'picks')} "
              f"market_signals={_count(conn, 'market_signal_table')} runs={_count(conn, 'runs')}")
        print(f"M2b 落库: llm_cache={_count(conn, 'llm_cache')} "
              f"llm_judgments={_count(conn, 'llm_judgments')} "
              f"explore_pool={_count(conn, 'explore_pool')} watchlist={_count(conn, 'watchlist')} "
              f"daily_reports={_count(conn, 'daily_reports')} "
              f"weekly_reports={_count(conn, 'weekly_reports')} "
              f"llm_status={daily.get('llm_status')}(非真实 LLM)")
        return 0
    finally:
        conn.close()
