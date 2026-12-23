"""每日输出:unknown 主角 + pass 配角 + fail 探索池。"""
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
    unk = [r for r in rows if r["route"] == "unknown"]
    pas = [r for r in rows if r["route"] == "pass"]
    fail = [r for r in rows if r["route"] == "fail"]

    # 空输入 ≠ 「unknown 为空」:拿不到数据(限流/全失败)不能被伪造成业务结论
    if not rows:
        print("\n统计: 无可评分候选(rows=0)")
        print("结论: 未获取到候选数据(Tier1 全部失败/被限流跳过)— 不是业务结论,不能据此校准")
        return

    def show(title, items, n):
        print(f"\n== {title} ==")
        for r in sorted(items, key=lambda x: -x["pct"])[:n]:
            score = r.get("trend_score")
            score_txt = f" score={score:.3f}" if score is not None else ""
            proxy_txt = " ·proxy(星/龄)" if r.get("is_proxy") else ""
            detail = r.get("gate_detail") or {}
            adopted_txt = " ·adopted" if detail.get("adopted") else ""
            print(f"  {r['full_name']:<36} {r['lang'] or '-':<12} {r['bucket'][0]:<9} {r['bucket'][1]:<8} "
                  f"pct={r['pct']:.2f} v={r['velocity']:.0f}/d{score_txt} forks={r['forks']}"
                  f"{'·forks>=5' if r['fork_heavy'] else ''} demand={r['demand']}"
                  f"{adopted_txt}{proxy_txt}")

    show("新面孔(unknown · 暂无需求数据,仅趋势信号)【主角】", unk, 5)
    show("熟悉项(pass · 有需求信号)【配角】", pas, 3)
    show("探索池(fail · 需求走低,交飞轮)", fail, 3)
    print(f"\n统计: unknown={len(unk)} pass={len(pas)} fail={len(fail)}")
    print("结论: " + ("unknown 冒头 ✓" if unk else "unknown 为空 ✗ → gate/阈值/锚定源需校准"))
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
        print(f"注: unknown 中 {missing_n} 条语言不在市场信号 seed(覆盖率缺口,≠ 项目质量): {dist}")
        print("    → 若该语言值得跟踪,用 --set-signal 补信号;否则把它当覆盖率缺口,别当「新」")
    if stale_n:
        print(f"注: unknown 中 {stale_n} 条信号已过期(> {STALE_DAYS}d),需更新 updated_at")
    proxy_n = sum(1 for r in rows if r.get("is_proxy"))
    if proxy_n:
        print(f"注: {proxy_n} 条使用冷启动代理(星/龄,无 30d 快照),非真实 Δstars 增速")
