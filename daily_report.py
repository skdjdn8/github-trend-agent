"""daily 输出(v5 形态):新面孔(unknown 主角) + 熟悉项(pass 配角) + 探索(探索池) + 关注池变化。

- 只消费 DB 中已有的 scores / repos.gate_result / LLM 结果;不把 forks/stars 作为 gate 输入。
- LLM 两级评判只作用于 gate=pass(见 llm.py);unknown 不做需求信号重判;fail 进探索池。
- 配额可配置:cfg.daily_new_faces(默认 5)/ daily_familiar(默认 3)/ daily_explore(默认 2);
  候选不足时取现有并在报告/输出中标注 shortfall。
- 同日重复运行幂等:已存在 daily_reports 直接复用,不重复选择/写 picks/抽取探索池。
- 落盘:DB picks/scores + daily_reports;Markdown/JSON 报告文件。
"""
import json
import os
from datetime import datetime, timezone

import calibration
import config
import explore
import llm
import profile as profile_mod
import storage
import watchlist

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _resolve_report_dir(report_dir=None):
    d = report_dir or config.DEFAULT_REPORT_DIR
    if not os.path.isabs(d):
        d = os.path.join(BASE_DIR, d)
    os.makedirs(d, exist_ok=True)
    return d


def load_rows_for_date(conn, date):
    """从 DB 读取某日 scores + repos.gate_result + snapshot(tier2/meta) 组装评分行。"""
    rows = []
    for s in storage.list_scores(conn, date):
        repo = storage.get_repo_by_id(conn, s["repo_id"])
        if not repo:
            continue
        snap = storage.get_snapshot(conn, s["repo_id"], date) or {}
        tier2 = snap.get("tier2") or {}
        meta = snap.get("meta") or {}
        gate_result = repo.get("gate_result")
        rows.append({
            "repo_id": s["repo_id"],
            "full_name": repo["full_name"],
            "description": repo.get("description"),
            "lang": repo.get("lang"),
            "stars": snap.get("stars") if snap else repo.get("stars"),
            "forks": snap.get("forks") if snap else repo.get("forks"),
            "bucket": [repo.get("lang_bucket"), repo.get("age_bucket")],
            "trend_score": s.get("trend_score"),
            "growth": s.get("growth"),
            "adoption_growth": s.get("adoption_growth"),
            "community": s.get("community"),
            "pulse": s.get("pulse"),
            "is_proxy": bool(s.get("is_proxy")),
            "gate_result": gate_result,
            "route": gate_result,
            "tier2": tier2 or None,
            "readme_excerpt": tier2.get("readme_excerpt"),
            "readme_sha": tier2.get("readme_sha"),
            "latest_commit_sha": tier2.get("latest_commit_sha"),
            "release_count": tier2.get("release_count"),
            "topics": meta.get("topics") or [],
        })
    return rows


def _trend_key(row):
    ts = row.get("trend_score")
    return (ts is not None, float(ts) if ts is not None else -1.0, row.get("full_name") or "")


def _pass_sort_key(row, prof=None):
    res = row.get("llm") or {}
    strong = res.get("strong") or {}
    q = strong.get("quality_score")
    verdict = strong.get("verdict")
    rank = {"strong_yes": 3, "weak_yes": 2, "no": 1}.get(verdict, 0)
    ts = row.get("trend_score")
    boost = profile_mod.boost_for_row(row, prof) if prof else 0.0
    if q is not None:
        q_eff = float(q) + boost
        ts_eff = float(ts) if ts is not None else -1.0
    else:
        q_eff = -1.0
        ts_eff = (float(ts) if ts is not None else -1.0) + boost
    return (
        1 if q is not None else 0,
        q_eff,
        rank,
        ts_eff,
        row.get("full_name") or "",
    )


def _base_entry(row):
    return {
        "full_name": row.get("full_name"),
        "description": row.get("description"),
        "lang": row.get("lang"),
        "stars": row.get("stars"),
        "forks": row.get("forks"),
        "trend_score": row.get("trend_score"),
        "gate_result": row.get("gate_result"),
        "is_proxy": bool(row.get("is_proxy")),
    }


def _explore_entry(conn, item, rows_by_name, date):
    row = rows_by_name.get(item["full_name"])
    if row:
        entry = _base_entry(row)
    else:
        repo = storage.get_repo(conn, item["full_name"])
        snap = storage.get_snapshot_on_or_before(conn, repo["id"], date) if repo else None
        entry = {
            "full_name": item["full_name"],
            "description": (repo or {}).get("description"),
            "lang": (repo or {}).get("lang"),
            "stars": (snap or {}).get("stars") if snap else (repo or {}).get("stars"),
            "forks": (snap or {}).get("forks") if snap else (repo or {}).get("forks"),
            "trend_score": (repo or {}).get("trend_score"),
            "gate_result": (repo or {}).get("gate_result") or "fail",
            "is_proxy": None,
        }
    entry.update({
        "cycle": item["cycle"],
        "draw_count": item["draw_count"],
        "source": item.get("source"),
        "reason": f"探索池轮转抽取(cycle={item['cycle']}, draw_count={item['draw_count']}, "
                  f"source={item.get('source') or '-'})",
        "verdict": "fail",
    })
    return entry


def _familiar_entry(row, prof=None):
    entry = _base_entry(row)
    res = row.get("llm") or {}
    strong = res.get("strong") or {}
    entry["llm_status"] = res.get("status")
    entry["llm_verdict"] = strong.get("verdict")
    entry["quality_score"] = strong.get("quality_score")
    entry["profile_boost"] = profile_mod.boost_for_row(row, prof) if prof else 0.0
    entry["reason"] = strong.get("reason") or res.get("reason") or "LLM 未给出深判结果"
    entry["evidence"] = strong.get("evidence") or []
    entry["unverified_flags"] = strong.get("unverified_flags") or []
    entry["scores"] = strong.get("scores")
    entry["tech_stack"] = strong.get("tech_stack")
    entry["cache_key"] = res.get("cache_key")
    return entry


def _pick_reason(channel, row, llm_res, explore_item=None):
    ts = row.get("trend_score")
    ts_txt = f"{ts:.3f}" if isinstance(ts, (int, float)) else "-"
    if channel == "pass":
        strong = (llm_res or {}).get("strong") or {}
        if strong:
            return (f"llm_quality={strong.get('quality_score')}; llm_verdict={strong.get('verdict')}; "
                    f"trend_score={ts_txt}; gate=pass")
        status = (llm_res or {}).get("status") or "unavailable"
        return f"llm={status}; trend_score={ts_txt}; gate=pass"
    if channel == "explore":
        item = explore_item or {}
        return (f"explore_pool cycle={item.get('cycle')} draw_count={item.get('draw_count')}; "
                f"trend_score={ts_txt}; gate={row.get('gate_result') or 'fail'}")
    return f"trend_score={ts_txt}; gate={row.get('gate_result') or 'unknown'}"


def _shortfall(channel, label, quota, actual, candidate_count):
    if quota > 0 and actual < quota:
        return {
            "channel": channel, "label": label, "quota": quota, "actual": actual,
            "candidates": candidate_count,
            "note": "候选不足,取现有并标注",
        }
    return None


def generate_daily(conn, date, cfg=None, provider=None, market=None, report_dir=None,
                   mock_llm=False):
    """生成(或幂等复用)某日 daily 报告,写 picks/报告文件。返回 report dict。"""
    cfg = cfg or config.AgentConfig()
    date = str(date)[:10]
    existing = storage.get_daily_report(conn, date)
    if existing is not None:
        files = write_daily_report(existing, report_dir or cfg.report_dir)
        out = dict(existing)
        out["replayed"] = True
        out["files"] = files
        return out

    rows = load_rows_for_date(conn, date)
    rows_by_name = {r["full_name"]: r for r in rows}
    if market is None:
        market = storage.get_market_signals(conn)
    if provider is None:
        provider = llm.get_provider(env=os.environ, mock=mock_llm, cfg=cfg)
    llm_state = llm.llm_status(provider)

    unknown_rows = [r for r in rows if r.get("gate_result") == "unknown"]
    pass_rows = [r for r in rows if r.get("gate_result") == "pass"]
    fail_rows = [r for r in rows if r.get("gate_result") == "fail"]

    # 1) LLM 两级评判:仅 gate=pass;unknown/fail 不调用 provider
    #    校准仅在显式启用时生效(权重/few-shot/prompt+缓存版本);否则与 v5 基线一致。
    cal_settings = calibration.active_settings(conn)
    llm_results = llm.judge_rows(conn, pass_rows, provider, date=date, cfg=cfg, market=market,
                                 calibration=cal_settings)
    for r in pass_rows:
        r["llm"] = llm_results.get(r["full_name"])

    # 2) 三栏选择(quota 可配置;不足取现有并标注)
    #    画像为空时行为与 M2b 完全一致;画像存在时仅影响 familiar/explore 排序与探索预算上限,
    #    gate 路由(gate_result)绝不改变。
    prof = profile_mod.get_profile(conn)
    q_new = max(int(cfg.daily_new_faces), 0)
    q_fam = max(int(cfg.daily_familiar), 0)
    q_exp = profile_mod.explore_quota(cfg.daily_explore, prof)

    unknown_sorted = sorted(unknown_rows, key=_trend_key, reverse=True)
    pass_sorted = sorted(pass_rows, key=lambda r: _pass_sort_key(r, prof), reverse=True)
    new_selected = unknown_sorted[:q_new]
    fam_selected = pass_sorted[:q_fam]

    # 3) 探索池:fail 注入 + 轮转抽取;不混入 pass 熟悉项
    explore.inject_fail_rows(conn, fail_rows, source="gate_fail")
    pass_names = {r["full_name"] for r in pass_rows}
    pref_fn = None
    if prof:
        pref_fn = lambda it: profile_mod.boost_for_row(it, prof)  # noqa: E731
    drawn = explore.draw(conn, date=date, n=q_exp, exclude=pass_names, pref_fn=pref_fn)
    explore_selected = []
    for item in drawn:
        row = rows_by_name.get(item["full_name"]) or {
            "full_name": item["full_name"],
            "gate_result": "fail",
            "trend_score": None,
        }
        entry = _explore_entry(conn, item, rows_by_name, date)
        entry["profile_boost"] = profile_mod.boost_for_row(item, prof) if prof else 0.0
        explore_selected.append(entry)

    # 4) 关注池变化(added/removed/changed)
    state_by_name = {
        r["full_name"]: {"stars": r.get("stars"), "gate_result": r.get("gate_result"),
                         "trend_score": r.get("trend_score")}
        for r in rows
    }
    wl_changes = watchlist.daily_changes(conn, date=date, state_by_name=state_by_name)

    # 5) 组装报告条目 + 持久化 picks
    new_entries, fam_entries, picks = [], [], []
    for r in new_selected:
        entry = _base_entry(r)
        entry["reason"] = f"新面孔(unknown): gate 无需求数据,仅趋势信号; trend_score=" \
                          f"{r.get('trend_score'):.3f}" if isinstance(r.get("trend_score"), (int, float)) else \
                          "新面孔(unknown): 仅趋势信号"
        entry["verdict"] = "unknown"
        new_entries.append(entry)
        reason = _pick_reason("unknown", r, None)
        storage.add_pick(conn, r["repo_id"], date, reason=reason, verdict="unknown", channel="unknown")
        picks.append({"channel": "unknown", "full_name": r["full_name"], "verdict": "unknown",
                      "reason": reason})
    for r in fam_selected:
        llm_res = r.get("llm") or {}
        strong = llm_res.get("strong") or {}
        entry = _familiar_entry(r, prof)
        fam_entries.append(entry)
        verdict = strong.get("verdict") or "pass"
        reason = _pick_reason("pass", r, llm_res)
        storage.add_pick(conn, r["repo_id"], date, reason=reason, verdict=verdict, channel="pass")
        picks.append({"channel": "pass", "full_name": r["full_name"], "verdict": verdict,
                      "reason": reason})
    for entry, item in zip(explore_selected, drawn):
        row = rows_by_name.get(item["full_name"]) or {
            "full_name": item["full_name"],
            "gate_result": "fail",
            "trend_score": None,
            "repo_id": item["repo_id"],
        }
        repo_id = row.get("repo_id") or item["repo_id"]
        reason = _pick_reason("explore", row, None, explore_item=item)
        storage.add_pick(conn, repo_id, date, reason=reason, verdict="fail", channel="explore")
        picks.append({"channel": "explore", "full_name": item["full_name"], "verdict": "fail",
                      "reason": reason})

    # 6) shortfalls / LLM 统计
    shortfalls = [x for x in [
        _shortfall("unknown", "新面孔", q_new, len(new_entries), len(unknown_rows)),
        _shortfall("pass", "熟悉项", q_fam, len(fam_entries), len(pass_rows)),
        _shortfall("explore", "探索", q_exp, len(explore_selected),
                   len(explore.list_pool(conn, active_only=True))),
    ] if x]
    status_counts = {}
    errors = []
    for name, res in llm_results.items():
        st = res.get("status")
        status_counts[st] = status_counts.get(st, 0) + 1
        if res.get("errors"):
            errors.append({"full_name": name, "status": st, "errors": res["errors"]})
    llm_info = {
        "status": llm_state,
        "provider": getattr(provider, "name", None),
        "judged_pass": len(pass_rows),
        "status_counts": status_counts,
        "cache_hits": status_counts.get("cached", 0),
        "errors": errors,
    }

    profile_info = {
        "present": bool(prof),
        "preferred_langs": (prof or {}).get("preferred_langs") or [],
        "preferred_lang_buckets": (prof or {}).get("preferred_lang_buckets") or [],
        "explore_budget": (prof or {}).get("explore_budget"),
        "label_count": (prof or {}).get("label_count", 0),
        "source": (prof or {}).get("source"),
    }
    personalization = {
        "applied": bool(prof),
        "scope": "仅影响 familiar/explore 排序(少量 boost)与探索配额上限;gate 路由不受画像影响",
        "gate_unchanged": True,
        "boost_familiar": [{"full_name": x["full_name"], "profile_boost": x.get("profile_boost")}
                           for x in fam_entries],
        "boost_explore": [{"full_name": x["full_name"], "profile_boost": x.get("profile_boost")}
                          for x in explore_selected],
    }
    # unknown 来源拆解:区分「语言不在市场信号 seed(覆盖率缺口)」与「信号过期」
    from gate import demand_state
    breakdown_langs = {}
    missing_n = stale_n = 0
    now_utc = datetime.now(timezone.utc)
    for r in unknown_rows:
        st = demand_state(r.get("lang"), market, now_utc)
        if st == "missing":
            missing_n += 1
            key = r.get("lang") or "-"
            breakdown_langs[key] = breakdown_langs.get(key, 0) + 1
        elif st == "stale":
            stale_n += 1
    unknown_breakdown = {
        "languages": dict(sorted(breakdown_langs.items(),
                                 key=lambda kv: (-kv[1], str(kv[0])))),
        "coverage_gap": missing_n,
        "stale_signal": stale_n,
        "note": "coverage_gap=语言不在市场信号 seed(覆盖率问题,≠ 项目质量); "
                "stale_signal=信号过期(>30d)",
    }
    report = {
        "date": date,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "llm_status": llm_state,
        "quotas": {"new_faces": q_new, "familiar": q_fam, "explore": q_exp},
        "profile": profile_info,
        "personalization": personalization,
        "calibration": {
            "enabled": cal_settings.get("enabled"),
            "status": cal_settings.get("status"),
            "active_version": cal_settings.get("version"),
            "baseline_version": cal_settings.get("baseline_version"),
            "prompt_version": cal_settings.get("prompt_version"),
            "quality_weights": cal_settings.get("quality_weights"),
            "baseline_quality_weights": cal_settings.get("baseline_quality_weights"),
            "few_shot_ids": cal_settings.get("few_shot_ids") or [],
        },
        "columns": {
            "new_faces": new_entries,
            "familiar": fam_entries,
            "explore": explore_selected,
            "watchlist_changes": wl_changes,
        },
        "shortfalls": shortfalls,
        "stats": {
            "unknown": len(unknown_rows),
            "pass": len(pass_rows),
            "fail": len(fail_rows),
            "selected": {"new_faces": len(new_entries), "familiar": len(fam_entries),
                         "explore": len(explore_selected)},
        },
        "unknown_breakdown": unknown_breakdown,
        "llm": llm_info,
        "picks": picks,
    }
    report["insight"] = llm.summarize_trends(report, market, provider, cfg)
    files = write_daily_report(report, report_dir or cfg.report_dir)
    storage.save_daily_report(conn, date, report)
    out = dict(report)
    out["replayed"] = False
    out["files"] = files
    return out


def render_daily_markdown(report):
    lines = [f"# Daily 报告 {report.get('date')}", ""]
    lines.append(f"- LLM 状态: `{report.get('llm_status')}`")
    quotas = report.get("quotas") or {}
    lines.append(f"- 配额: 新面孔={quotas.get('new_faces')} 熟悉项={quotas.get('familiar')} "
                 f"探索={quotas.get('explore')}")
    prof_info = report.get("profile") or {}
    if prof_info.get("present"):
        lines.append(f"- 画像个性化: 已启用 preferred_langs={prof_info.get('preferred_langs')} "
                     f"explore_budget={prof_info.get('explore_budget')} "
                     f"(仅影响 familiar/explore 排序与探索配额,不改变 gate)")
    else:
        lines.append("- 画像个性化: 未启用(画像为空,行为与 M2b 一致)")
    cal_info = report.get("calibration") or {}
    lines.append(f"- 校准: active_version={cal_info.get('active_version')} "
                 f"baseline_version={cal_info.get('baseline_version')} "
                 f"enabled={cal_info.get('enabled')} prompt_version={cal_info.get('prompt_version')}")
    stats = report.get("stats") or {}
    lines.append(f"- 统计: unknown={stats.get('unknown')} pass={stats.get('pass')} "
                 f"fail={stats.get('fail')}")
    ub = report.get("unknown_breakdown") or {}
    if ub.get("coverage_gap") or ub.get("stale_signal"):
        lang_txt = ", ".join(f"{k}×{v}" for k, v in (ub.get("languages") or {}).items())
        lines.append(f"- unknown 来源: 未覆盖语言={ub.get('coverage_gap', 0)}"
                     + (f"（{lang_txt}）" if lang_txt else "")
                     + f" · 信号过期={ub.get('stale_signal', 0)}"
                     + " —— 未覆盖语言=seed 没有该语言(覆盖率缺口,≠ 项目质量)")
    if report.get("replayed"):
        lines.append("- 幂等复用: 同日已有报告,未重复选择/写入")
    cols = report.get("columns") or {}
    lines.append("")
    lines.append("## 新面孔(unknown · 主角)")
    new = cols.get("new_faces") or []
    if not new:
        lines.append("(无)")
    for x in new:
        lines.append(f"- **{x['full_name']}** · {x.get('lang') or '-'} · "
                     f"trend_score={x.get('trend_score')} · {x.get('reason')}")
    lines.append("")
    lines.append("## 熟悉项(pass · 配角,按 LLM 深判/质量排序)")
    fam = cols.get("familiar") or []
    if not fam:
        lines.append("(无)")
    for x in fam:
        lines.append(f"- **{x['full_name']}** · {x.get('lang') or '-'} · "
                     f"quality={x.get('quality_score')} · verdict={x.get('llm_verdict') or '-'} · "
                     f"trend_score={x.get('trend_score')} · {x.get('reason')}")
    lines.append("")
    lines.append("## 探索(fail/探索池)")
    exp = cols.get("explore") or []
    if not exp:
        lines.append("(无)")
    for x in exp:
        lines.append(f"- **{x['full_name']}** · {x.get('lang') or '-'} · "
                     f"cycle={x.get('cycle')} draw_count={x.get('draw_count')} · {x.get('reason')}")
    lines.append("")
    lines.append("## 关注池变化")
    wl = cols.get("watchlist_changes") or {}
    if not any(wl.get(k) for k in ("added", "removed", "changed")):
        lines.append("(无变化)")
    for action, label in [("added", "added"), ("removed", "removed"), ("changed", "changed")]:
        for x in wl.get(action) or []:
            detail = x.get("detail")
            lines.append(f"- {label}: {x['full_name']}" + (f" ({detail})" if detail else ""))
    shortfalls = report.get("shortfalls") or []
    if shortfalls:
        lines.append("")
        lines.append("## 候选不足标注")
        for s in shortfalls:
            lines.append(f"- {s['label']}({s['channel']}): 配额 {s['quota']} / 实际 {s['actual']} "
                         f"/ 候选 {s.get('candidates')} — {s['note']}")
    llm_info = report.get("llm") or {}
    lines.append("")
    lines.append(f"## LLM 信息")
    lines.append(f"- provider={llm_info.get('provider')} status={llm_info.get('status')} "
                 f"judged_pass={llm_info.get('judged_pass')} cache_hits={llm_info.get('cache_hits')} "
                 f"status_counts={json.dumps(llm_info.get('status_counts') or {}, ensure_ascii=False)}")
    if llm_info.get("status") == "unavailable":
        lines.append("- LLM 未配置(缺少 LLM_API_KEY): 未调用真实模型,熟悉项按 trend_score 回退排序,"
                     "不伪造 verdict/分数")
    if llm_info.get("errors"):
        lines.append(f"- LLM 错误/校验失败记录: {len(llm_info['errors'])} 条(详见 JSON)")
    lines.append("")
    return "\n".join(lines)


def write_daily_report(report, report_dir=None):
    d = _resolve_report_dir(report_dir)
    date = report.get("date")
    json_path = os.path.join(d, f"daily-{date}.json")
    md_path = os.path.join(d, f"daily-{date}.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_daily_markdown(report))
    return {"json": json_path, "markdown": md_path}


def print_daily_report(report):
    cols = report.get("columns") or {}
    print(f"\n== Daily {report.get('date')} · v5 四栏 == (LLM 状态: {report.get('llm_status')})")
    print("-- 新面孔(unknown · 主角) --")
    for x in cols.get("new_faces") or []:
        print(f"  {x['full_name']:<36} {x.get('lang') or '-':<12} trend_score={x.get('trend_score')}")
    print("-- 熟悉项(pass · 配角) --")
    for x in cols.get("familiar") or []:
        print(f"  {x['full_name']:<36} {x.get('lang') or '-':<12} "
              f"quality={x.get('quality_score')} verdict={x.get('llm_verdict') or '-'} "
              f"trend_score={x.get('trend_score')}")
    print("-- 探索(fail/探索池) --")
    for x in cols.get("explore") or []:
        print(f"  {x['full_name']:<36} {x.get('lang') or '-':<12} "
              f"cycle={x.get('cycle')} draw_count={x.get('draw_count')}")
    print("-- 关注池变化 --")
    wl = cols.get("watchlist_changes") or {}
    if not any(wl.get(k) for k in ("added", "removed", "changed")):
        print("  (无变化)")
    for action in ("added", "removed", "changed"):
        for x in wl.get(action) or []:
            print(f"  {action}: {x['full_name']}" + (f" ({x.get('detail')})" if x.get("detail") else ""))
    for s in report.get("shortfalls") or []:
        print(f"  [候选不足] {s['label']}({s['channel']}): 配额 {s['quota']} / 实际 {s['actual']} "
              f"/ 候选 {s.get('candidates')} — {s['note']}")
    stats = report.get("stats") or {}
    print(f"统计: unknown={stats.get('unknown')} pass={stats.get('pass')} fail={stats.get('fail')}")
    if stats.get("unknown"):
        print("结论: unknown 冒头 ✓")
    ub = report.get("unknown_breakdown") or {}
    if ub.get("coverage_gap"):
        lang_txt = ", ".join(f"{k}×{v}" for k, v in (ub.get("languages") or {}).items())
        print(f"注: unknown 中 {ub['coverage_gap']} 条语言不在市场信号 seed(覆盖率缺口,≠ 项目质量): {lang_txt}")
    if ub.get("stale_signal"):
        print(f"注: unknown 中 {ub['stale_signal']} 条信号已过期(>30d)")
    if report.get("llm_status") == "unavailable":
        print("注: LLM 未配置(llm_status=unavailable),未伪造 verdict/分数")
    if report.get("replayed"):
        print("幂等: 同日报告已存在,复用已有选择与落库结果")
    files = report.get("files") or {}
    if files:
        print(f"报告文件: {files.get('markdown')} ; {files.get('json')}")
