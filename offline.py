"""离线端到端链路(fixture):T0 → Tier1 → Tier2 → trend_score → gate → daily/weekly 输出/落库。

M2b:使用确定性 mock LLM(明确标记 mock,不冒充真实 LLM)跑通两级评判、缓存、探索池、
最小关注池、daily 四栏与 weekly 周报,报告文件落盘;不联网。
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import anchors
import buckets
import calibration
import daily_report
import feedback
import flywheel
import llm
import metrics
import offline_fixtures
import output
import pipeline
import profile as profile_mod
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


def run_offline_m3(cfg, now, seed_data=None, seed_path=None):
    """M3 最终离线闭环:
    fixture → 评分 → mock LLM → daily/weekly(day0) → 反馈 fixture(offline_fixture)
    → 画像 → 飞轮(晋升/淘汰/预算) → 离线校准(基线/校准,显式启用) → 下一轮(day1) daily/weekly。

    全部数据/反馈/LLM 均为离线 fixture 或 mock,明确标记,不联网、不伪造真实结果。
    """
    db_path = storage.resolve_db_path(cfg.db_path or None)
    if db_path == ":memory:":
        print("--offline-m3 需要文件 DB(跨阶段复用同一库),请显式 --db PATH", file=sys.stderr)
        return 2
    date0 = now.strftime("%Y-%m-%d")
    date_prev = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    print("== M3 离线闭环(全部为 offline_fixture / mock LLM,非真实数据/非真实反馈/非真实 LLM)==")

    # 1) day0:现有 M2b 离线链路(T0..daily/weekly, mock LLM)
    rc = run_offline(cfg, now, seed_data=seed_data, seed_path=seed_path)
    if rc != 0:
        return rc

    conn = storage.connect(db_path)
    storage.init_db(conn)
    try:
        # 2) 反馈 fixture(明确标记 offline_fixture)
        items = offline_fixtures.feedback_items(date0, date_prev=date_prev)
        imp = feedback.import_items(conn, items, default_source="offline_fixture",
                                    default_date=date0)
        print(f"\n[闭环 2/6] 反馈导入(offline_fixture, 非真实用户反馈): total={imp['total']} "
              f"inserted={imp['inserted']} duplicates={imp['duplicates']} invalid={imp['invalid']}")
        summary_fb = feedback.summarize(conn)
        print(f"  labels 汇总: {summary_fb}")

        # 3) 画像推导
        prof = profile_mod.rebuild_profile(conn, cfg=cfg)
        print(f"[闭环 3/6] 画像: preferred_langs={prof['preferred_langs']} "
              f"preferred_lang_buckets={prof['preferred_lang_buckets']} "
              f"explore_budget={prof['explore_budget']} "
              f"(base={prof['explore_budget_base']} adj={prof['explore_budget_adjustment']}) "
              f"contains_fixture={prof['data_quality']['contains_fixture_samples']}")

        # 4) 飞轮:晋升/淘汰/预算
        fw_dry = flywheel.run(conn, date=date0, cfg=cfg, dry_run=True)
        print(f"[闭环 4/6] 飞轮 dry-run: counts={fw_dry['counts']} budget={fw_dry['budget']}")
        fw = flywheel.run(conn, date=date0, cfg=cfg, dry_run=False)
        print(f"  飞轮 applied: counts={fw['counts']} budget={fw['budget']} "
              f"explore_budget_after={fw.get('explore_budget_after')}")
        for a in fw["actions"]:
            print(f"    {a['action']}: {a['full_name']} — {a['reason']}")
        wl_active = [w["full_name"] for w in watchlist.list_watchlist(conn, active_only=True)]
        print(f"  关注池 active={wl_active}")

        # 5) 离线校准(样本足够 → ready;显式启用供下一轮使用;报告同时给出基线/校准)
        cal = calibration.calibrate(conn, cfg=cfg)
        print(f"[闭环 5/6] 校准: status={cal['status']} samples={cal['sample_count']} "
              f"positive={cal['positive_count']} negative={cal['negative_count']} "
              f"version={cal['version']} enabled_before={cal['enabled']}")
        print("  baseline:   trend_weights="
              f"{json.dumps(cal['baseline']['trend_weights'], ensure_ascii=False)} "
              f"quality_weights={json.dumps(cal['baseline']['quality_weights'], ensure_ascii=False)}")
        if cal.get("calibrated"):
            print("  calibrated: trend_weights="
                  f"{json.dumps(cal['calibrated']['trend_weights'], ensure_ascii=False)} "
                  f"quality_weights={json.dumps(cal['calibrated']['quality_weights'], ensure_ascii=False)} "
                  f"few_shot_ids={cal['few_shot_ids']}")
            cal = calibration.enable(conn)
            settings = calibration.active_settings(conn)
            print(f"  显式启用校准: enabled={settings['enabled']} version={settings['version']} "
                  f"prompt_version={settings['prompt_version']} "
                  f"few_shot={[ex['full_name'] for ex in settings['few_shot']]}")
        cache_before_day1 = _count(conn, "llm_cache")
        labels_before = _count(conn, "labels")
        watchlist_events_before = _count(conn, "watchlist_events")
        flywheel_events_before = _count(conn, "flywheel_events")
        weekly_reports_before_day1 = _count(conn, "weekly_reports")
    finally:
        conn.close()

    # 6) 下一轮(day1):使用已启用校准 + 画像 + 飞轮后的探索预算
    day1 = now + timedelta(days=1)
    print(f"\n[闭环 6/6] 下一轮 {day1.strftime('%Y-%m-%d')} "
          f"(校准已启用 + 画像个性化 + 探索预算下调; 仍为 fixture/mock)")
    rc2 = run_offline(cfg, day1, seed_data=seed_data, seed_path=seed_path)
    if rc2 != 0:
        return rc2

    conn = storage.connect(db_path)
    try:
        daily1 = storage.get_daily_report(conn, day1.strftime("%Y-%m-%d")) or {}
        weekly1 = storage.get_weekly_report(conn, weekly.week_key(day1.date())) or {}
        cal_after = calibration.load_calibration(conn) or {}
        settings_after = calibration.active_settings(conn)
        prof_after = profile_mod.get_profile(conn) or {}
        cache_after = _count(conn, "llm_cache")
        summary = {
            "markers": {
                "data_source": "offline_fixture",
                "feedback_source": "offline_fixture",
                "llm": "mock",
                "real_external_calls": 0,
                "note": "M3 离线闭环:所有数据/反馈/LLM 均为 fixture/mock,非真实数据/非真实反馈/非真实 LLM,不代表真实结果",
            },
            "day0": date0,
            "day1": day1.strftime("%Y-%m-%d"),
            "feedback": summary_fb,
            "profile": {
                "preferred_langs": prof_after.get("preferred_langs"),
                "preferred_lang_buckets": prof_after.get("preferred_lang_buckets"),
                "explore_budget": prof_after.get("explore_budget"),
                "contains_fixture_samples": (prof_after.get("data_quality") or {}).get(
                    "contains_fixture_samples"),
            },
            "flywheel": {
                "counts": fw["counts"],
                "actions": [{"action": a["action"], "full_name": a["full_name"],
                             "reason": a["reason"]} for a in fw["actions"]],
                "budget_before": fw["budget"]["before"],
                "budget_after": fw.get("explore_budget_after"),
                "watchlist_active": [w["full_name"] for w in
                                     watchlist.list_watchlist(conn, active_only=True)],
                "watchlist_events_total": watchlist_events_before,
                "flywheel_events_total": flywheel_events_before,
            },
            "calibration": {
                "status": cal_after.get("status"),
                "version": cal_after.get("version"),
                "enabled": settings_after.get("enabled"),
                "baseline_version": settings_after.get("baseline_version"),
                "prompt_version": settings_after.get("prompt_version"),
                "sample_count": cal_after.get("sample_count"),
                "few_shot_ids": cal_after.get("few_shot_ids"),
                "baseline": cal_after.get("baseline"),
                "calibrated": cal_after.get("calibrated"),
                "trend_weights_active": settings_after.get("trend_weights"),
                "quality_weights_active": settings_after.get("quality_weights"),
            },
            "next_round": {
                "daily_date": daily1.get("date"),
                "llm_status": daily1.get("llm_status"),
                "calibration": daily1.get("calibration"),
                "profile": daily1.get("profile"),
                "quotas": daily1.get("quotas"),
                "personalization_applied": (daily1.get("personalization") or {}).get("applied"),
                "familiar": [x.get("full_name") for x in
                             (daily1.get("columns") or {}).get("familiar") or []],
                "explore": [x.get("full_name") for x in
                            (daily1.get("columns") or {}).get("explore") or []],
                "weekly_week": weekly1.get("week"),
                "weekly_replayed": bool(weekly1) and (
                    _count(conn, "weekly_reports") == weekly_reports_before_day1),
            },
            "counts": {
                "labels": _count(conn, "labels"),
                "labels_delta_day1": _count(conn, "labels") - labels_before,
                "llm_cache_before_day1": cache_before_day1,
                "llm_cache_after_day1": cache_after,
                "llm_cache_delta_day1": cache_after - cache_before_day1,
                "flywheel_events": _count(conn, "flywheel_events"),
                "watchlist_rows": _count(conn, "watchlist"),
            },
            "report_files": {
                "daily_day0": os.path.join(
                    daily_report._resolve_report_dir(cfg.report_dir), f"daily-{date0}.json"),
                "daily_day1": os.path.join(
                    daily_report._resolve_report_dir(cfg.report_dir),
                    f"daily-{day1.strftime('%Y-%m-%d')}.json"),
                "weekly": os.path.join(
                    daily_report._resolve_report_dir(cfg.report_dir),
                    f"weekly-{weekly.week_key(day1.date())}.json"),
            },
        }
        report_dir = daily_report._resolve_report_dir(cfg.report_dir)
        summary_path = os.path.join(report_dir, "m3-offline-summary.json")
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        summary["report_files"]["m3_summary"] = summary_path
        started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        storage.record_run(conn, started_at, started_at, "offline_m3", "ok", summary)
        print(f"\nM3 离线闭环摘要: labels={summary['counts']['labels']} "
              f"flywheel={fw['counts']} watchlist_active={summary['flywheel']['watchlist_active']} "
              f"budget={summary['flywheel']['budget_before']}→{summary['flywheel']['budget_after']}")
        print(f"校准: status={summary['calibration']['status']} "
              f"version={summary['calibration']['version']} "
              f"enabled={summary['calibration']['enabled']} "
              f"prompt_version={summary['calibration']['prompt_version']}")
        print(f"下一轮 daily: date={summary['next_round']['daily_date']} "
              f"llm_status={summary['next_round']['llm_status']} "
              f"calibration_enabled={(summary['next_round']['calibration'] or {}).get('enabled')} "
              f"profile_present={(summary['next_round']['profile'] or {}).get('present')} "
              f"quotas={summary['next_round']['quotas']}")
        print(f"llm_cache: day0={cache_before_day1} → day1={cache_after} "
              f"(delta={summary['counts']['llm_cache_delta_day1']}, 校准版 prompt 缓存独立)")
        print(f"标记: {json.dumps(summary['markers'], ensure_ascii=False)}")
        print(f"M3 闭环摘要文件: {summary_path}")
        return 0
    finally:
        conn.close()
