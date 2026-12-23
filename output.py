"""每日输出预览(P0):按 trend_score 排名;gate 退场为每项旁注标签。"""
from datetime import datetime, timezone

FORKS_DISPLAY_MIN = 5


def daily(rows, market, now=None, gate_fn=None, demand_fn=None, gate_detail_fn=None, config=None):
    from gate import (STALE_DAYS, demand_state, effective_demand, gate, gate_detail,
                      stale_days_of)
    gate_fn = gate_fn or gate
    demand_fn = demand_fn or effective_demand
    gate_detail_fn = gate_detail_fn or gate_detail
    now = now or datetime.now(timezone.utc)
    for r in rows:
        detail = gate_detail_fn(r, market, now, config)
        r["gate_detail"] = detail
        r["route"] = detail["route"] if isinstance(detail, dict) else gate_fn(r, market, now)
        r["demand"] = demand_fn(r.get("lang"), market, now)
        r["fork_heavy"] = r["forks"] >= FORKS_DISPLAY_MIN

    # 空输入 ≠ 「unknown 为空」:拿不到数据(限流/全失败)不能被伪造成业务结论
    if not rows:
        print("\n统计: 无可评分候选(rows=0)")
        print("结论: 未获取到候选数据(Tier1 全部失败/被限流跳过)— 不是业务结论,不能据此校准")
        return

    # P0:排名以 trend_score 为主;gate(route)只作每项旁注标签,不再决定分栏/主角
    ranked = sorted(rows, key=lambda r: (r.get("trend_score") is not None,
                                         r.get("trend_score") or 0.0), reverse=True)
    print("\n== 今日热度榜 Top10(按 trend_score;gate 仅作旁注标签) ==")
    for r in ranked[:10]:
        score = r.get("trend_score")
        score_txt = f"{score:.3f}" if score is not None else "-"
        proxy_txt = " ·proxy(星/龄)" if r.get("is_proxy") else ""
        detail = r.get("gate_detail") or {}
        adopted_txt = " ·adopted" if detail.get("adopted") else ""
        print(f"  {r['full_name']:<36} {r['lang'] or '-':<12} {r['bucket'][0]:<9} {r['bucket'][1]:<8} "
              f"trend={score_txt} v={r['velocity']:.0f}/d forks={r['forks']}"
              f"{'·forks>=5' if r['fork_heavy'] else ''} gate={r['route']} demand={r['demand']}"
              f"{adopted_txt}{proxy_txt}")

    unk = [r for r in rows if r["route"] == "unknown"]
    pas = [r for r in rows if r["route"] == "pass"]
    fail = [r for r in rows if r["route"] == "fail"]
    print(f"\n统计(gate 标签分布): unknown={len(unk)} pass={len(pas)} fail={len(fail)}")
    print("说明: 分栏/排名由 trend_score 主导;gate 仅作每项旁注标签(不再把 unknown 当主角)")
    # unknown 来源拆解:让「真新」与「seed 没覆盖这个语言」一眼可区分
    missing_n = stale_n = 0
    missing_langs = {}
    sd = stale_days_of(config)
    for r in rows:
        st = demand_state(r.get("lang"), market, now, sd)
        if st == "missing":
            missing_n += 1
            key = r.get("lang") or "-"
            missing_langs[key] = missing_langs.get(key, 0) + 1
        elif st == "stale":
            stale_n += 1
    if missing_n:
        dist = ", ".join(f"{k}×{v}" for k, v in sorted(missing_langs.items(),
                                                          key=lambda kv: (-kv[1], str(kv[0]))))
        print(f"注: unknown 标签中 {missing_n} 条语言不在市场信号 seed(覆盖率缺口,≠ 项目质量): {dist}")
    if stale_n:
        print(f"注: unknown 标签中 {stale_n} 条信号已过期(> {STALE_DAYS}d),需更新 updated_at")
    proxy_n = sum(1 for r in rows if r.get("is_proxy"))
    if proxy_n:
        print(f"注: {proxy_n} 条使用冷启动代理(星/龄,无 30d 快照),非真实 Δstars 增速")
