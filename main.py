"""GitHub 趋势 Agent —— v5 M2a 入口。

链路:T0 粗筛 → Tier1 元数据 → Tier2 深挖(可选) → trend_score → gate → 每日输出/落库。
纯标准库、零第三方依赖。

运行:
  mock(无网络,验证路由逻辑):  python main.py --mock
  离线完整链路(fixture):      python main.py --offline [--db :memory:]
  真实(未认证,有速率限制):    python main.py [--top-n 20]
  真实(带 token):              set GH_TOKEN=xxx && python main.py
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import adapters
import anchors
import calibration
import daily_report
import doctor
import explore
import feedback
import flywheel
import gate as gate_mod
import github_api
import metrics
import offline
import output
import pipeline
import profile as profile_mod
import review
import scoring
import storage
import tier2
import tiers
import watchlist
import weekly
from buckets import LANG_BUCKETS, age_bucket, lang_bucket
from config import AgentConfig, load_config
from github_api import GhError, gh_get, gh_rate_limit

TOP_N = 40                 # Tier1 用 REST 拉元数据的候选数(可用 --top-n 覆盖)
FORKS_DISPLAY_MIN = 5      # 仅展示标记:forks 是热度,不是生产采用,不参与 gate
STALE_DAYS = 30            # market_signal_table 过期阈值
MAX_RETRIES = github_api.MAX_RETRIES
RETRY_BACKOFF = github_api.RETRY_BACKOFF

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SEED_PATH = os.path.join(BASE_DIR, "market_signal_seed.json")


# ---------------- 向后兼容包装(旧测试/旧调用方) ----------------
def tier0_search(token, now, queries=None, window_days=90, budget=None):
    return tiers.tier0_search(token, now, fetch=gh_get, queries=queries,
                               window_days=window_days, budget=budget)


def tier1_meta(full_name, token):
    return tiers.tier1_meta(full_name, token, fetch=gh_get)


def trend_score(repos, now):
    return scoring.trend_score(repos, now)


def effective_demand(lang, market, now=None):
    return gate_mod.effective_demand(lang, market, now)


def gate(row, market, now=None, config=None):
    return gate_mod.gate(row, market, now, config)


def gate_detail(row, market, now=None, config=None):
    return gate_mod.gate_detail(row, market, now, config)


def daily(rows, market, now=None, config=None):
    return output.daily(rows, market, now=now, gate_fn=gate, demand_fn=effective_demand,
                        gate_detail_fn=gate_mod.gate_detail, config=config)


def load_seed(path=None):
    with open(path or DEFAULT_SEED_PATH, encoding="utf-8") as f:
        return json.load(f)


def mock_rows():
    return [
        {"full_name": "tauri-apps/tauri",  "language": "Rust",       "created_at": "2026-12-10T00:00:00Z", "stargazers_count": 900,    "forks_count": 3},
        {"full_name": "ziglang/zig", "language": "Zig",        "created_at": "2026-12-01T00:00:00Z", "stargazers_count": 1200,   "forks_count": 1},
        {"full_name": "vitejs/vite", "language": "TypeScript", "created_at": "2026-11-20T00:00:00Z", "stargazers_count": 600,    "forks_count": 2},
        {"full_name": "mature/golang-lib", "language": "Go",      "created_at": "2024-01-01T00:00:00Z", "stargazers_count": 120000, "forks_count": 8000},
        {"full_name": "fun/php-blog",   "language": "PHP",        "created_at": "2026-10-01T00:00:00Z", "stargazers_count": 5000,   "forks_count": 3},
    ]


# ---------------- CLI ----------------
def build_parser():
    ap = argparse.ArgumentParser(description="GitHub 趋势 Agent v5 M2a")
    ap.add_argument("--mock", action="store_true", help="无网络 5 样本自测(保留旧行为)")
    ap.add_argument("--offline", action="store_true", help="无网络完整链路(fixture T0→T1→T2→score→gate→daily/weekly)")
    ap.add_argument("--offline-m3", action="store_true", help="M3 最终离线闭环(fixture→daily/weekly→反馈→画像/飞轮→校准→下一轮;需文件 DB)")
    ap.add_argument("--daily", action="store_true", help="仅生成某日 daily 报告(消费 DB 已有 scores/gate/LLM 结果)")
    ap.add_argument("--weekly", action="store_true", help="生成周报(top10+主题+动量,消费 DB 已有数据)")
    ap.add_argument("--report-dir", default=None, help="报告输出目录(默认 logs/reports)")
    ap.add_argument("--llm-mock", action="store_true", help="使用确定性 mock LLM(离线测试;不冒充真实 LLM)")
    ap.add_argument("--doctor", action="store_true", help="就绪检查(环境/凭据/数据源/DB/调度;不打印密钥)")
    ap.add_argument("--review", action="store_true", help="交互式人工复核当日候选(写 labels,source=manual_review)")
    ap.add_argument("--review-top", type=int, default=10, help="--review 复核候选数(默认 10)")
    ap.add_argument("--daily-new", type=int, default=None, help="daily 新面孔配额(默认 5)")
    ap.add_argument("--daily-familiar", type=int, default=None, help="daily 熟悉项配额(默认 3)")
    ap.add_argument("--daily-explore", type=int, default=None, help="daily 探索项配额(默认 2)")
    ap.add_argument("--top-n", type=int, default=None, help="Tier1 拉取元数据的候选数上限(默认 %(default)s)")
    ap.add_argument("--tier2-n", type=int, default=None, help="Tier2 深挖的 repo 数上限(默认 min(top_n, 30))")
    ap.add_argument("--db", default=None, help="SQLite 库路径(默认 data/trend_agent.db 或环境变量 TREND_AGENT_DB)")
    ap.add_argument("--window-days", type=int, default=None, help="T0 created 窗口天数(默认 90;显式扩大才会出现 90-180d/≥180d 桶样本)")
    ap.add_argument("--skip-tier2", action="store_true", help="跳过 Tier2 深挖")
    ap.add_argument("--config", default=None, help="JSON 配置文件路径(阈值等)")
    ap.add_argument("--init-db", action="store_true", help="仅初始化/迁移 DB 后退出")
    ap.add_argument("--import-seed", nargs="?", const=DEFAULT_SEED_PATH, default=None, help="导入市场信号 seed JSON 到 DB")
    ap.add_argument("--set-signal", default=None, metavar="STACK", help="手工写入/更新某语言的市场信号")
    ap.add_argument("--level", default=None, help="配合 --set-signal:rising|neutral|declining")
    ap.add_argument("--source", default="manual", help="配合 --set-signal:来源")
    ap.add_argument("--updated-at", default=None, help="配合 --set-signal:YYYY-MM-DD(默认今天 UTC)")
    ap.add_argument("--show-market", action="store_true", help="打印 DB 中的市场信号")
    ap.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD(默认今天 UTC;用于 daily/weekly/关注池/探索池)")
    # 关注池(最小持久化,为 M3 留接口)
    ap.add_argument("--watchlist-add", default=None, metavar="FULL_NAME", help="加入关注池")
    ap.add_argument("--watchlist-remove", default=None, metavar="FULL_NAME", help="移出关注池")
    ap.add_argument("--watchlist-list", action="store_true", help="列出关注池")
    ap.add_argument("--watchlist-note", default=None, help="配合 --watchlist-add:备注")
    ap.add_argument("--watchlist-source", default="manual", help="配合 --watchlist-add:来源(默认 manual)")
    # 探索池
    ap.add_argument("--explore-add", default=None, metavar="FULL_NAME", help="显式加入探索池")
    ap.add_argument("--explore-remove", default=None, metavar="FULL_NAME", help="从探索池停用")
    ap.add_argument("--explore-seed", nargs="+", default=None, metavar="FULL_NAME", help="按顺序显式 seed 探索池")
    ap.add_argument("--explore-reorder", nargs="+", default=None, metavar="FULL_NAME", help="按顺序重排探索池")
    ap.add_argument("--explore-reset", action="store_true", help="配合 --explore-seed:先清空探索池")
    ap.add_argument("--explore-list", action="store_true", help="列出探索池")
    # M3:反馈/标签
    ap.add_argument("--feedback", default=None, metavar="FULL_NAME", help="记录一条反馈(配合 --signal)")
    ap.add_argument("--signal", default=None, help="配合 --feedback:up|down|star")
    ap.add_argument("--dwell-ms", default=None, help="配合 --feedback:停留时长毫秒(非负整数)")
    ap.add_argument("--import-feedback", default=None, metavar="PATH", help="批量导入反馈 JSON/CSV")
    ap.add_argument("--labels-list", action="store_true", help="列出 labels 标签(便于人工核对)")
    # M3:画像
    ap.add_argument("--profile-show", action="store_true", help="显示用户画像(可解释推导结果)")
    ap.add_argument("--profile-rebuild", action="store_true", help="从 labels/watchlist 重建画像")
    ap.add_argument("--profile-set", nargs="+", default=None, metavar="KEY=VALUE", help="手工设置画像字段")
    ap.add_argument("--profile-import", default=None, metavar="PATH", help="导入画像 JSON")
    # M3:飞轮
    ap.add_argument("--flywheel", action="store_true", help="运行飞轮(晋升/降级/淘汰 + 探索预算调整)")
    ap.add_argument("--flywheel-dry-run", action="store_true", help="飞轮 dry-run 摘要(不写库)")
    # M3:离线校准
    ap.add_argument("--calibrate", action="store_true", help="基于已标注 labels 离线校准权重/few-shot(样本不足→pending)")
    ap.add_argument("--calibrate-enable", action="store_true", help="显式启用当前 ready 校准版本")
    ap.add_argument("--calibrate-disable", action="store_true", help="回退到 v5 基线权重(保留校准记录)")
    ap.add_argument("--calibration-show", action="store_true", help="显示校准状态与基线/校准权重")
    # M3:调度(与 scheduler.py 等价;--loop 请直接运行 python scheduler.py --loop)
    ap.add_argument("--scheduler-run-due", action="store_true", help="检查 due 并执行到期调度任务")
    ap.add_argument("--scheduler-run-now", action="store_true", help="立即执行调度任务(忽略 due)")
    ap.add_argument("--scheduler-task", action="append", choices=["daily", "weekly", "flywheel", "calibrate"],
                    default=None, help="配合 --scheduler-run-now:只执行指定任务(可重复)")
    ap.add_argument("--scheduler-status", action="store_true", help="显示调度状态")
    ap.add_argument("--scheduler-now", default=None, help="调度假时钟/指定时间 ISO")
    return ap


def _open_db(db_path):
    conn = storage.connect(db_path)
    storage.init_db(conn)
    return conn


def _parse_cli_date(value):
    if not value:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"--date 需要 YYYY-MM-DD,得到 {value!r}")
    return value


def _handle_db_commands(args, cfg):
    """处理 DB 管理命令(市场信号/关注池/探索池)。返回 (handled, rc)。"""
    pool_cmds = any([args.explore_add, args.explore_remove, args.explore_seed,
                     args.explore_reorder, args.explore_list])
    watch_cmds = any([args.watchlist_add, args.watchlist_remove, args.watchlist_list])
    feedback_cmds = any([args.feedback, args.import_feedback is not None, args.labels_list])
    profile_cmds = any([args.profile_show, args.profile_rebuild, args.profile_set,
                        args.profile_import])
    flywheel_cmds = any([args.flywheel, args.flywheel_dry_run])
    cal_cmds = any([args.calibrate, args.calibrate_enable, args.calibrate_disable,
                    args.calibration_show])
    if not any([args.init_db, args.import_seed is not None, args.set_signal, args.show_market,
                pool_cmds, watch_cmds, feedback_cmds, profile_cmds, flywheel_cmds, cal_cmds]):
        return False, 0
    db_path = storage.resolve_db_path(args.db)
    conn = _open_db(db_path)
    try:
        try:
            cmd_date = _parse_cli_date(args.date)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return True, 2
        # ---- 关注池 ----
        if args.watchlist_add:
            res = watchlist.add(conn, args.watchlist_add, date=cmd_date,
                                note=args.watchlist_note, source=args.watchlist_source)
            print(f"关注池 {res['action']}: {res['full_name']}")
        if args.watchlist_remove:
            res = watchlist.remove(conn, args.watchlist_remove, date=cmd_date)
            print(f"关注池 {res['action']}: {res['full_name']}")
        if args.watchlist_list:
            items = watchlist.list_watchlist(conn, active_only=True)
            if not items:
                print("(关注池为空)")
            for it in items:
                print(f"  {it['full_name']:<36} source={it.get('source') or '-':<10} "
                      f"stars={it.get('stars')} gate={it.get('gate_result') or '-'} "
                      f"trend={it.get('trend_score')}")
        # ---- 探索池 ----
        if args.explore_seed is not None:
            added = explore.seed_pool(conn, args.explore_seed, source="seed", reset=args.explore_reset)
            print(f"探索池 seed: 处理 {len(args.explore_seed)} 项, 新增 {added} 项")
        if args.explore_add:
            res = explore.add_repo(conn, args.explore_add, source="manual")
            print(f"探索池 {'已加入' if res['added'] else '已存在(幂等)'}: {res['full_name']}")
        if args.explore_reorder is not None:
            n = explore.reorder_pool(conn, args.explore_reorder)
            print(f"探索池重排: 更新 {n} 项")
        if args.explore_remove:
            ok = explore.remove_repo(conn, args.explore_remove)
            print(f"探索池{'已停用' if ok else '未找到'}: {args.explore_remove}")
        if args.explore_list:
            items = explore.list_pool(conn, active_only=True)
            if not items:
                print("(探索池为空)")
            for it in items:
                print(f"  {it['full_name']:<36} rank={it['seed_rank']} source={it.get('source') or '-':<10} "
                      f"draw_count={it['draw_count']} last={it.get('last_drawn_date') or '-'} "
                      f"cycle={it['drawn_at_cycle']}")
        if args.import_seed is not None:
            data = load_seed(args.import_seed)
            n = storage.import_market_signals(conn, data)
            print(f"已导入市场信号 {n} 条 → {db_path}")
        if args.set_signal:
            if not args.level:
                print("--set-signal 需要同时提供 --level", file=sys.stderr)
                return True, 2
            if args.level not in ("rising", "neutral", "declining"):
                print(f"非法 level: {args.level}(允许 rising|neutral|declining)", file=sys.stderr)
                return True, 2
            updated_at = args.updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d")
            storage.upsert_market_signal(conn, args.set_signal, args.level, args.source, updated_at)
            print(f"已写入市场信号: {args.set_signal}={args.level} source={args.source} updated_at={updated_at}")
        if args.show_market:
            signals = storage.get_market_signals(conn)
            if not signals:
                print("(市场信号表为空)")
            for stack, sig in signals.items():
                print(f"  {stack:<12} level={sig['level']:<10} source={sig.get('source') or '-':<10} updated_at={sig['updated_at']}")
        # ---- 反馈/标签(M3) ----
        rc = 0
        if args.feedback:
            if not args.signal:
                print("--feedback 需要同时提供 --signal up|down|star", file=sys.stderr)
                return True, 2
            try:
                res = feedback.record(conn, args.feedback, args.signal,
                                      date=args.date or cmd_date, dwell_ms=args.dwell_ms,
                                      source=args.source)
            except feedback.FeedbackError as e:
                print(f"反馈校验失败: {e}", file=sys.stderr)
                return True, 2
            print(f"反馈 {res['action']}: {res['full_name']} signal={res['signal']} "
                  f"date={res['date']} source={res['source']} dwell_ms={res.get('dwell_ms')} id={res['id']}")
        if args.import_feedback is not None:
            try:
                res = feedback.import_file(conn, args.import_feedback,
                                           default_source=args.source, default_date=cmd_date)
            except feedback.FeedbackError as e:
                print(f"反馈导入失败: {e}", file=sys.stderr)
                return True, 2
            print(f"反馈导入: total={res['total']} inserted={res['inserted']} "
                  f"duplicates={res['duplicates']} invalid={res['invalid']} "
                  f"default_source={args.source}")
            for err in res["errors"]:
                print(f"  [invalid #{err['index']}] {err['error']}", file=sys.stderr)
            if res["invalid"]:
                rc = 2
        if args.labels_list:
            labels = feedback.list_feedback(conn, date=args.date)
            if not labels:
                print("(labels 为空)")
            for lb in labels:
                print(f"  {lb['date']} {lb['full_name']:<36} signal={lb.get('feedback'):<5} "
                      f"dwell_ms={lb.get('dwell_ms')} source={lb.get('source') or '-'} id={lb['id']}")
            s = feedback.summarize(conn, date=args.date)
            print(f"labels 汇总: total={s['total']} up={s['signals']['up']} "
                  f"down={s['signals']['down']} star={s['signals']['star']} sources={s['sources']}")
        # ---- 画像(M3) ----
        if args.profile_rebuild:
            prof = profile_mod.rebuild_profile(conn, cfg=cfg)
            print(f"画像已重建: label_count={prof['label_count']} "
                  f"preferred_langs={prof['preferred_langs']} explore_budget={prof['explore_budget']}")
        if args.profile_set is not None:
            try:
                prof = profile_mod.set_fields(conn, args.profile_set, cfg=cfg)
            except ValueError as e:
                print(f"画像设置失败: {e}", file=sys.stderr)
                return True, 2
            print(f"画像已更新(manual_set): preferred_langs={prof.get('preferred_langs')} "
                  f"explore_budget={prof.get('explore_budget')}")
        if args.profile_import is not None:
            try:
                prof = profile_mod.import_profile(conn, args.profile_import, cfg=cfg)
            except (OSError, ValueError) as e:
                print(f"画像导入失败: {e}", file=sys.stderr)
                return True, 2
            print(f"画像已导入: preferred_langs={prof.get('preferred_langs')} "
                  f"explore_budget={prof.get('explore_budget')}")
        if args.profile_show:
            prof = profile_mod.get_profile(conn)
            if not prof:
                print("(画像为空: 无 labels/watchlist 推导结果;个性化不生效,行为与 M2b 一致)")
            else:
                print(f"画像: label_count={prof.get('label_count')} "
                      f"watchlist_count={prof.get('watchlist_count')} source={prof.get('source')}")
                print(f"  behavior={json.dumps(prof.get('behavior'), ensure_ascii=False)}")
                print(f"  language_weights={json.dumps(prof.get('language_weights'), ensure_ascii=False)}")
                print(f"  lang_bucket_weights={json.dumps(prof.get('lang_bucket_weights'), ensure_ascii=False)}")
                print(f"  preferred_langs={prof.get('preferred_langs')} "
                      f"preferred_lang_buckets={prof.get('preferred_lang_buckets')}")
                print(f"  explore_budget={prof.get('explore_budget')} "
                      f"(base={prof.get('explore_budget_base')} "
                      f"adjustment={prof.get('explore_budget_adjustment')} "
                      f"bounds={prof.get('explore_budget_bounds')})")
                dq = prof.get("data_quality") or {}
                print(f"  data_quality: {dq.get('note')}")
                print(f"  scope: {(prof.get('rules') or {}).get('personalization_scope')}")
        # ---- 飞轮(M3) ----
        if args.flywheel_dry_run:
            res = flywheel.run(conn, date=args.date or cmd_date, cfg=cfg, dry_run=True)
            print(flywheel.format_summary(res))
        if args.flywheel:
            res = flywheel.run(conn, date=args.date or cmd_date, cfg=cfg, dry_run=False)
            print(flywheel.format_summary(res))
        # ---- 离线校准(M3) ----
        if args.calibrate:
            cal = calibration.calibrate(conn, cfg=cfg)
            print(f"校准完成: status={cal['status']} version={cal.get('version')} "
                  f"enabled={cal.get('enabled')} samples={cal['sample_count']}/{cal['min_samples']}")
            print(calibration.format_summary(cal, calibration.active_settings(conn)))
        if args.calibrate_enable:
            try:
                cal = calibration.enable(conn)
            except ValueError as e:
                print(f"校准启用失败: {e}", file=sys.stderr)
                return True, 2
            print(f"校准已启用: version={cal['version']} prompt_version="
                  f"{calibration.active_settings(conn)['prompt_version']}")
            print(calibration.format_summary(cal, calibration.active_settings(conn)))
        if args.calibrate_disable:
            cal = calibration.disable(conn)
            print("校准已回退基线: enabled=False active_version="
                  f"{calibration.active_settings(conn)['version']}")
            if cal:
                print(calibration.format_summary(cal, calibration.active_settings(conn)))
        if args.calibration_show:
            print(calibration.format_summary(calibration.load_calibration(conn),
                                             calibration.active_settings(conn)))
        if args.init_db and not (args.import_seed is not None or args.set_signal or args.show_market):
            print(f"DB 已初始化/迁移: {db_path} (schema v{storage.schema_version(conn)})")
        return True, rc
    finally:
        conn.close()


def _handle_scheduler_commands(args, cfg):
    if not any([args.scheduler_run_due, args.scheduler_run_now, args.scheduler_status]):
        return False, 0
    import scheduler
    try:
        now = scheduler._parse_now(args.scheduler_now)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return True, 2
    db_path = storage.resolve_db_path(args.db)
    if args.scheduler_status:
        print(json.dumps(scheduler.status(db_path, now=now, cfg=cfg),
                         ensure_ascii=False, indent=2))
    if args.scheduler_run_due:
        res = scheduler.run_due(db_path, now=now, cfg=cfg)
        print(scheduler.format_result(res))
    if args.scheduler_run_now:
        res = scheduler.run_now(db_path, now=now, cfg=cfg, tasks=args.scheduler_task)
        print(scheduler.format_result(res))
    return True, 0


def _apply_cli_config(cfg, args):
    if args.top_n is not None:
        cfg.top_n = max(args.top_n, 0)
    if args.tier2_n is not None:
        cfg.tier2_n = max(args.tier2_n, 0)
    if args.window_days is not None:
        cfg.window_days = args.window_days
    if args.skip_tier2:
        cfg.skip_tier2 = True
    if args.offline:
        cfg.offline = True
    if args.report_dir is not None:
        cfg.report_dir = args.report_dir
    if args.daily_new is not None:
        cfg.daily_new_faces = max(args.daily_new, 0)
    if args.daily_familiar is not None:
        cfg.daily_familiar = max(args.daily_familiar, 0)
    if args.daily_explore is not None:
        cfg.daily_explore = max(args.daily_explore, 0)
    return cfg


def _prepare_market(conn, seed_data=None):
    market, seeded = anchors.ensure_seed_loaded(conn, seed_path=DEFAULT_SEED_PATH, seed_data=seed_data)
    if seeded:
        print(f"市场信号: 已从 seed 导入 {len(market)} 条到 DB(保留 source/updated_at)")
    else:
        print(f"市场信号: 从 DB 读取 {len(market)} 条(不覆盖手工更新)")
    return market


def _run_mock(cfg, now, args):
    # mock 默认内存库,避免测试/演示触碰生产 DB;显式 --db 或环境变量时用文件库
    if args.db or os.environ.get(storage.ENV_DB):
        db_path = storage.resolve_db_path(args.db)
    else:
        db_path = ":memory:"
    conn = storage.connect(db_path)
    storage.init_db(conn)
    try:
        market = _prepare_market(conn, seed_data=load_seed())
    finally:
        conn.close()
    rows = trend_score(mock_rows(), now)
    daily(rows, market, now, config=cfg)
    return 0


def _run_offline(cfg, now, args):
    return offline.run_offline(cfg, now, seed_data=load_seed())


def _run_daily(cfg, args):
    try:
        date = _parse_cli_date(args.date)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    db_path = storage.resolve_db_path(args.db)
    conn = _open_db(db_path)
    try:
        report = daily_report.generate_daily(
            conn, date, cfg=cfg, report_dir=cfg.report_dir, mock_llm=args.llm_mock)
        daily_report.print_daily_report(report)
        return 0
    finally:
        conn.close()


def _run_weekly(cfg, args):
    try:
        date = _parse_cli_date(args.date)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    db_path = storage.resolve_db_path(args.db)
    conn = _open_db(db_path)
    try:
        report = weekly.generate_weekly(conn, date, cfg=cfg, report_dir=cfg.report_dir)
        weekly.print_weekly_report(report)
        return 0
    finally:
        conn.close()


def _run_real(cfg, now, progress=None):
    """真实 GitHub 扫描。progress(phase, done, total) 可选,用于后台任务上报进度(0-100)。"""
    prog = progress or (lambda phase, done=0, total=100, note=None: None)
    token = os.environ.get("GH_TOKEN")
    search_remaining = None
    core_remaining = None
    prog("限流预检", 5, 100)
    try:
        res = gh_rate_limit(token)
        core = res.get("core", {})
        search = res.get("search", {})
        search_remaining = search.get("remaining")
        core_remaining = core.get("remaining")
        print(f"限流预检: search remaining={search.get('remaining')}/{search.get('limit')} "
              f"reset={search.get('reset')} | core remaining={core.get('remaining')}/{core.get('limit')} "
              f"reset={core.get('reset')} | auth={'token' if token else 'anonymous'}")
    except GhError as e:
        print(f"限流预检失败(继续尝试): {e}", file=sys.stderr)
    all_queries = tiers.build_queries(now, cfg.window_days)
    plan = tiers.plan_queries(now, cfg.window_days, max_queries=cfg.search_max_queries,
                              token=bool(token), search_remaining=search_remaining)
    skipped = len(all_queries) - len(plan)
    print(f"T0 查询计划: window_days={cfg.window_days} 年龄桶可达={tiers.reachable_age_buckets(cfg.window_days)} "
          f"queries={len(plan)}/{len(all_queries)}" + (f" skipped={skipped}(受 Search 额度约束)" if skipped else ""))
    prog("T0 搜索", 15, 100)
    try:
        cands = tier0_search(token, now, queries=[p["query"] for p in plan])
    except GhError as e:
        print(f"T0 粗筛失败: {e}", file=sys.stderr)
        return 2
    top_n = max(cfg.top_n, 0)
    selected = tiers.select_candidates(cands, top_n, now)
    shortfalls = tiers.quota_shortfalls(selected)
    print(f"T0 候选: {len(cands)} 个,桶配额选择后 {len(selected)} 个,取前 {top_n} 个拉取元数据")
    if shortfalls:
        print(f"T0 桶配额未满(样本不足): {shortfalls}")
    top_names = [c["full_name"] for c in selected[:top_n]]
    rows = None
    prog("Tier1 元数据", 30, 100)
    if token:
        try:
            res = tiers.tier1_graphql(top_names, token)
            rows = res["repos"]
            for err in res["errors"]:
                if err.get("full_name"):
                    print(f"skip {err['full_name']}: {err.get('message')}", file=sys.stderr)
            print(f"Tier1 GraphQL 批量: 成功 {len(rows)} 个, 错误 {len(res['errors'])} 条")
        except GhError as e:
            print(f"Tier1 GraphQL 失败,回退 REST: {e}", file=sys.stderr)
            rows = None
    if rows is None:
        res = tiers.tier1_rest(top_names, token, fetch=tier1_meta, sleep_fn=time.sleep)
        rows = res["repos"]
        for err in res["errors"]:
            if err.get("aborted"):
                print(err["message"], file=sys.stderr)
            else:
                print(f"skip {err.get('full_name')}: {err.get('message')}", file=sys.stderr)

    # 缺/坏 created_at 的候选无法算龄/分桶:先剔除并提示,不让一条坏数据终止整轮
    rows = rows or []
    rows, bad_created = pipeline.drop_invalid_created_at(rows)
    if bad_created:
        print(f"跳过 {len(bad_created)} 条缺/坏 created_at 的候选: {bad_created[:5]}", file=sys.stderr)

    tier2_by_name = {}
    prog("Tier2 深挖", 40, 100)
    if rows and not cfg.skip_tier2:
        limit = min(len(rows), cfg.tier2_n)
        adapter = adapters.get_dependents_adapter()
        print(f"Tier2 深挖: 目标 {limit} 个 repo; dependents 适配器={adapter.name}"
              f"({'已配置' if adapter.configured() else '未配置,优雅降级'})")
        budget = cfg.tier2_budget_calls
        if not budget and not token and core_remaining is not None:
            budget = max(int(core_remaining) - 1, 0)      # 留 1 次余量,不突破匿名 core 额度

        def _t2_progress(done, total):
            prog("Tier2 深挖", 40 + (round(done / total * 35) if total else 0), 100)

        tier2_by_name = tier2.deep_dive_many(
            [r["full_name"] for r in rows[:limit]], token, now, limit=limit,
            dependents_adapter=adapter, budget_calls=budget, progress=_t2_progress)
        missing_counts = {}
        truncated_count = 0
        for d in tier2_by_name.values():
            for f in d.get("missing", []):
                missing_counts[f] = missing_counts.get(f, 0) + 1
            if d.get("truncated_fields"):
                truncated_count += 1
        print(f"Tier2 完成: {len(tier2_by_name)} 个 repo; 缺失字段计数={missing_counts}")
        if truncated_count:
            print(f"Tier2 提示: {truncated_count} 个 repo 的 contributors/commits/issues 翻页到上限仍被截断"
                  f"(大仓库不再静默钉在 100 封顶,但计数可能偏低)")
    elif rows and cfg.skip_tier2:
        print("Tier2 深挖: 已跳过(--skip-tier2)")

    market = None
    scored = []
    date = now.strftime("%Y-%m-%d")
    prog("评分与 gate", 80, 100)
    if rows:
        db_path = storage.resolve_db_path(cfg.db_path or None)
        conn = storage.connect(db_path)
        storage.init_db(conn)
        try:
            market = _prepare_market(conn)
            pipeline.record_tier1(conn, rows, now, tier2_by_name=tier2_by_name)
            histories = pipeline.load_histories(conn, rows, now)
            for r in rows:
                r["tier2"] = tier2_by_name.get(r["full_name"])
                h = histories.get(r["full_name"], {})
                r["history"] = h
                r["metrics"] = metrics.compute_velocity_metrics(
                    r.get("stargazers_count") or 0, h)
            n30 = sum(1 for r in rows if (r.get("metrics") or {}).get("v30") is not None)
            print(f"快照落库: {len(rows)} 条 → {db_path}; 有30d历史={n30} 无历史(冷启动代理)={len(rows) - n30}")
            cal_settings = calibration.active_settings(conn)
            scored = scoring.trend_score(
                rows, now,
                weights=cal_settings["trend_weights"] if cal_settings["enabled"] else None)
            # gate 路由由旧输出函数填充(route/gate_detail);先路由,再落库。
            daily(scored, market, now, config=cfg)
            persisted = pipeline.persist_scores(conn, scored, date)
            print(f"v5 落库: scores={persisted}; weights_version={cal_settings['version']} "
                  f"enabled={cal_settings['enabled']}")
        finally:
            conn.close()
    if market is None:
        market = load_seed()
    rows = scored
    if not rows:
        daily(rows, market, now, config=cfg)
    if rows:
        db_path = storage.resolve_db_path(cfg.db_path or None)
        conn = storage.connect(db_path)
        storage.init_db(conn)
        try:
            # 数据已更新:失效当日缓存日报,使其基于最新数据重新生成
            storage.delete_daily_report(conn, date)
            prog("生成日报", 90, 100)
            report = daily_report.generate_daily(
                conn, date, cfg=cfg, market=market, report_dir=cfg.report_dir,
                mock_llm=False)
            daily_report.print_daily_report(report)
        finally:
            conn.close()
    prog("完成", 100, 100)
    return 0


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return 2
    cfg = _apply_cli_config(cfg, args)
    cfg.db_path = args.db or ""

    if args.doctor:
        return doctor.run_doctor(cfg)

    handled, rc = _handle_db_commands(args, cfg)
    if handled:
        return rc

    handled, rc = _handle_scheduler_commands(args, cfg)
    if handled:
        return rc

    if args.review:
        try:
            date = _parse_cli_date(args.date)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        db_path = storage.resolve_db_path(args.db)
        conn = _open_db(db_path)
        try:
            review.run_review(conn, date, cfg=cfg, top_n=args.review_top)
        finally:
            conn.close()
        return 0

    now = datetime.now(timezone.utc)
    if (args.daily or args.weekly) and not args.offline:
        rc = 0
        if args.daily:
            rc = _run_daily(cfg, args)
        if rc == 0 and args.weekly:
            rc = _run_weekly(cfg, args)
        return rc
    if args.offline_m3:
        return offline.run_offline_m3(cfg, now, seed_data=load_seed())
    if args.mock and not args.offline:
        return _run_mock(cfg, now, args)
    if cfg.offline:
        return _run_offline(cfg, now, args)
    return _run_real(cfg, now)


if __name__ == "__main__":
    raise SystemExit(main())
