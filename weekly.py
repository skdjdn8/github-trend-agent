"""weekly 周报(v5 ⑧):top10 + 主题 + 动量,基于 DB snapshots/scores/picks 汇总。

- v5「完整 top10 移入周报」:周报输出完整 top10(不只 daily 的 2–3 条)。
- 主题:确定性规则(语言桶 / 语言 / topics 频次);LLM 主题摘要可选,缺失/异常时回退确定性结果。
- 动量:本周最新快照 stars 对比上周快照(stars 差值,source=snapshot);
  缺少上周快照时标注代理(source=proxy, proxy_trend_score),不伪装成真实差值。
- 落盘 Markdown/JSON 报告文件 + weekly_reports 表;同周重跑幂等复用。
"""
import json
import os
from datetime import date as date_cls, datetime, timedelta, timezone

import buckets
import config
import llm
import storage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_cls):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def week_key(date):
    d = _parse_date(date)
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def week_range(date):
    d = _parse_date(date)
    monday = d - timedelta(days=d.weekday())
    sunday = monday + timedelta(days=6)
    return monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")


def _resolve_report_dir(report_dir=None):
    d = report_dir or config.DEFAULT_REPORT_DIR
    if not os.path.isabs(d):
        d = os.path.join(BASE_DIR, d)
    os.makedirs(d, exist_ok=True)
    return d


def _collect_week_data(conn, start, end):
    """汇总周内每个 repo 的最新 score、快照(stars/动量)、topics、picks。"""
    scores_all = storage.list_scores(conn)
    latest_score = {}
    for s in scores_all:
        d = str(s["date"])[:10]
        if start <= d <= end:
            cur = latest_score.get(s["repo_id"])
            if cur is None or d >= str(cur["date"])[:10]:
                latest_score[s["repo_id"]] = s
    picks_all = storage.list_picks(conn)
    picks_by_repo = {}
    for p in picks_all:
        d = str(p["date"])[:10]
        if start <= d <= end:
            picks_by_repo.setdefault(p["repo_id"], []).append({
                "date": d, "channel": p.get("channel"), "verdict": p.get("verdict"),
                "reason": p.get("reason"),
            })
    entries = []
    for repo_id, score in latest_score.items():
        repo = storage.get_repo_by_id(conn, repo_id)
        if not repo:
            continue
        snaps = storage.list_snapshots(conn, repo_id)
        in_week = [s for s in snaps if start <= str(s["date"])[:10] <= end]
        before = [s for s in snaps if str(s["date"])[:10] < start]
        cur_snap = in_week[-1] if in_week else None
        prev_snap = before[-1] if before else None
        stars_now = cur_snap.get("stars") if cur_snap else repo.get("stars")
        stars_prev = prev_snap.get("stars") if prev_snap else None
        topics = []
        if cur_snap and isinstance(cur_snap.get("meta"), dict):
            topics = cur_snap["meta"].get("topics") or []
        if stars_prev is not None and stars_now is not None and stars_prev > 0:
            delta = stars_now - stars_prev
            momentum = {"value": delta, "pct": round(delta / stars_prev, 4),
                        "source": "snapshot", "from": stars_prev, "to": stars_now,
                        "prev_date": str(prev_snap["date"])[:10]}
        else:
            momentum = {"value": None, "pct": None, "source": "proxy",
                        "proxy_trend_score": score.get("trend_score"),
                        "note": "缺少上周快照,无法计算真实 stars 差值;以 trend_score 代理"}
        lang = repo.get("lang")
        entries.append({
            "repo_id": repo_id,
            "full_name": repo["full_name"],
            "description": repo.get("description"),
            "lang": lang,
            "lang_bucket": repo.get("lang_bucket") or buckets.lang_bucket(lang),
            "gate_result": repo.get("gate_result"),
            "trend_score": score.get("trend_score"),
            "is_proxy": bool(score.get("is_proxy")),
            "score_date": str(score["date"])[:10],
            "stars": stars_now,
            "topics": topics,
            "momentum": momentum,
            "picks": picks_by_repo.get(repo_id, []),
        })
    return entries


def extract_themes(entries):
    """确定性主题提取:语言桶 / 语言 / topics 频次降序(同频按名称排序)。"""
    bucket_counts, lang_counts, topic_counts = {}, {}, {}
    for e in entries:
        b = e.get("lang_bucket") or "其他"
        bucket_counts[b] = bucket_counts.get(b, 0) + 1
        lang = e.get("lang") or "unknown"
        lang_counts[lang] = lang_counts.get(lang, 0) + 1
        for t in e.get("topics") or []:
            if isinstance(t, str) and t:
                topic_counts[t] = topic_counts.get(t, 0) + 1

    def ranked(counts, key_name):
        return [{key_name: k, "count": v}
                for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    buckets_r = ranked(bucket_counts, "theme")
    langs_r = ranked(lang_counts, "theme")
    topics_r = ranked(topic_counts, "theme")
    highlights = []
    if buckets_r:
        highlights.append("语言桶: " + ", ".join(f"{x['theme']}({x['count']})" for x in buckets_r[:3]))
    if topics_r:
        highlights.append("Topics: " + ", ".join(f"{x['theme']}({x['count']})" for x in topics_r[:5]))
    return {
        "source": "deterministic",
        "language_buckets": buckets_r,
        "languages": langs_r,
        "topics": topics_r,
        "highlights": highlights,
        "llm_summary": None,
    }


def compute_momentum(top10, all_entries):
    real = [e for e in all_entries if e["momentum"]["source"] == "snapshot"]
    if real:
        deltas = [e["momentum"]["value"] for e in real]
        return {
            "source": "snapshot",
            "repos_with_snapshot": len(real),
            "repos_total": len(all_entries),
            "avg_stars_delta": round(sum(deltas) / len(deltas), 2),
            "positive": sum(1 for d in deltas if d > 0),
            "negative": sum(1 for d in deltas if d < 0),
            "flat": sum(1 for d in deltas if d == 0),
            "note": "真实差值 = 本周最新快照 stars − 上周快照 stars",
        }
    if not all_entries:
        return {"source": "none", "repos_with_snapshot": 0, "repos_total": 0,
                "avg_stars_delta": None, "note": "无周内评分数据"}
    proxy_vals = [e["momentum"].get("proxy_trend_score") for e in all_entries
                  if e["momentum"].get("proxy_trend_score") is not None]
    return {
        "source": "proxy",
        "repos_with_snapshot": 0,
        "repos_total": len(all_entries),
        "avg_stars_delta": None,
        "avg_trend_score": round(sum(proxy_vals) / len(proxy_vals), 4) if proxy_vals else None,
        "note": "缺少上周快照,使用 trend_score 代理(非真实差值)",
    }


def generate_weekly(conn, date, cfg=None, report_dir=None, provider=None, theme_llm=None):
    """生成(或幂等复用)某周周报;返回 report dict。"""
    cfg = cfg or config.AgentConfig()
    week = week_key(date)
    start, end = week_range(date)
    existing = storage.get_weekly_report(conn, week)
    if existing is not None:
        files = write_weekly_report(existing, report_dir or cfg.report_dir)
        out = dict(existing)
        out["replayed"] = True
        out["files"] = files
        return out

    entries = _collect_week_data(conn, start, end)
    # top10 排序:trend_score 降序,同分按 full_name
    entries_sorted = sorted(
        entries,
        key=lambda e: (e.get("trend_score") is not None,
                       e.get("trend_score") if e.get("trend_score") is not None else -1,
                       e["full_name"]),
        reverse=True,
    )
    top10 = []
    for rank, e in enumerate(entries_sorted[:10], 1):
        item = dict(e)
        item["rank"] = rank
        top10.append(item)

    themes = extract_themes(entries)
    if theme_llm is not None:
        try:
            summary = theme_llm(themes, top10)
            if summary:
                themes["llm_summary"] = summary
                themes["source"] = "llm+deterministic"
        except Exception as e:
            themes["llm_error"] = str(e)
            themes["source"] = "deterministic_fallback"

    momentum = compute_momentum(top10, entries)
    llm_state = llm.llm_status(provider) if provider is not None else "unavailable"
    picks_total = sum(len(e.get("picks") or []) for e in entries)
    report = {
        "week": week,
        "start": start,
        "end": end,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "llm_status": llm_state,
        "stats": {"repos": len(entries), "top10": len(top10), "picks": picks_total},
        "top10": top10,
        "themes": themes,
        "momentum": momentum,
        "notes": [
            "v5:完整 top10 移入周报;daily 只保留新面孔/熟悉项/探索/关注池变化",
            "主题为确定性规则提取(语言桶/语言/topics);LLM 摘要可选,缺失时回退",
        ],
    }
    files = write_weekly_report(report, report_dir or cfg.report_dir)
    storage.save_weekly_report(conn, week, report)
    out = dict(report)
    out["replayed"] = False
    out["files"] = files
    return out


def render_weekly_markdown(report):
    lines = [f"# Weekly 周报 {report.get('week')} ({report.get('start')} ~ {report.get('end')})", ""]
    stats = report.get("stats") or {}
    lines.append(f"- 周内项目数: {stats.get('repos')} · top10: {stats.get('top10')} · "
                 f"picks: {stats.get('picks')} · LLM 状态: `{report.get('llm_status')}`")
    if report.get("replayed"):
        lines.append("- 幂等复用: 同周已有周报")
    lines.append("")
    lines.append("## Top10(完整)")
    top10 = report.get("top10") or []
    if not top10:
        lines.append("(无数据)")
    else:
        lines.append("| # | 项目 | 语言 | trend_score | gate | stars | 动量 | 来源 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for e in top10:
            m = e.get("momentum") or {}
            if m.get("source") == "snapshot":
                mom = f"{m.get('value'):+d} ({m.get('pct')})"
            else:
                mom = f"proxy: trend_score={m.get('proxy_trend_score')}"
            lines.append(f"| {e.get('rank')} | {e['full_name']} | {e.get('lang') or '-'} | "
                         f"{e.get('trend_score')} | {e.get('gate_result') or '-'} | "
                         f"{e.get('stars')} | {mom} | {m.get('source')} |")
    lines.append("")
    lines.append("## 主题(确定性规则)")
    themes = report.get("themes") or {}
    lines.append(f"- 来源: `{themes.get('source')}`")
    for h in themes.get("highlights") or []:
        lines.append(f"- {h}")
    if themes.get("llm_summary"):
        lines.append(f"- LLM 摘要: {themes['llm_summary']}")
    if themes.get("llm_error"):
        lines.append(f"- LLM 主题摘要失败已回退确定性结果: {themes['llm_error']}")
    lines.append("")
    lines.append("## 动量(本周 vs 上周)")
    mom = report.get("momentum") or {}
    lines.append(f"- 来源: `{mom.get('source')}` · {mom.get('note')}")
    if mom.get("source") == "snapshot":
        lines.append(f"- 平均 stars 差值: {mom.get('avg_stars_delta')} · 上升 {mom.get('positive')} "
                     f"/ 下降 {mom.get('negative')} / 持平 {mom.get('flat')} "
                     f"(有快照 {mom.get('repos_with_snapshot')}/{mom.get('repos_total')})")
    elif mom.get("source") == "proxy":
        lines.append(f"- 代理平均 trend_score: {mom.get('avg_trend_score')} "
                     f"(有快照 0/{mom.get('repos_total')},非真实差值)")
    lines.append("")
    return "\n".join(lines)


def write_weekly_report(report, report_dir=None):
    d = _resolve_report_dir(report_dir)
    week = report.get("week")
    json_path = os.path.join(d, f"weekly-{week}.json")
    md_path = os.path.join(d, f"weekly-{week}.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_weekly_markdown(report))
    return {"json": json_path, "markdown": md_path}


def print_weekly_report(report):
    print(f"\n== Weekly {report.get('week')} ({report.get('start')} ~ {report.get('end')}) ==")
    print("-- Top10(完整) --")
    for e in report.get("top10") or []:
        m = e.get("momentum") or {}
        mom = (f"{m.get('value'):+d}" if m.get("source") == "snapshot"
               else f"proxy(trend={m.get('proxy_trend_score')})")
        print(f"  #{e.get('rank'):<2} {e['full_name']:<36} {e.get('lang') or '-':<12} "
              f"trend={e.get('trend_score')} gate={e.get('gate_result') or '-':<8} "
              f"stars={e.get('stars')} momentum={mom} [{m.get('source')}]")
    themes = report.get("themes") or {}
    print(f"-- 主题(source={themes.get('source')}) --")
    for h in themes.get("highlights") or []:
        print(f"  {h}")
    if themes.get("llm_summary"):
        print(f"  LLM: {themes['llm_summary']}")
    mom = report.get("momentum") or {}
    print(f"-- 动量(source={mom.get('source')}) -- {mom.get('note')}")
    if mom.get("source") == "snapshot":
        print(f"  平均 stars 差值={mom.get('avg_stars_delta')} 上升={mom.get('positive')} "
              f"下降={mom.get('negative')} 持平={mom.get('flat')}")
    elif mom.get("source") == "proxy":
        print(f"  代理平均 trend_score={mom.get('avg_trend_score')} (非真实差值)")
    if report.get("replayed"):
        print("幂等: 同周周报已存在,复用已有结果")
    files = report.get("files") or {}
    if files:
        print(f"报告文件: {files.get('markdown')} ; {files.get('json')}")
