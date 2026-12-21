"""每日输出:unknown 主角 + pass 配角 + fail 探索池。"""
from datetime import datetime, timezone

FORKS_DISPLAY_MIN = 5


def daily(rows, market, now=None, gate_fn=None, demand_fn=None):
    from gate import effective_demand, gate
    gate_fn = gate_fn or gate
    demand_fn = demand_fn or effective_demand
    now = now or datetime.now(timezone.utc)
    for r in rows:
        r["route"] = gate_fn(r, market, now)
        r["demand"] = demand_fn(r.get("lang"), market, now)
        r["fork_heavy"] = r["forks"] >= FORKS_DISPLAY_MIN
    unk = [r for r in rows if r["route"] == "unknown"]
    pas = [r for r in rows if r["route"] == "pass"]
    fail = [r for r in rows if r["route"] == "fail"]

    def show(title, items, n):
        print(f"\n== {title} ==")
        for r in sorted(items, key=lambda x: -x["pct"])[:n]:
            print(f"  {r['full_name']:<36} {r['lang'] or '-':<12} {r['bucket'][0]:<9} {r['bucket'][1]:<8} "
                  f"pct={r['pct']:.2f} v={r['velocity']:.0f}/d forks={r['forks']}"
                  f"{'·forks>=5' if r['fork_heavy'] else ''} demand={r['demand']}")

    show("新面孔(unknown · 尚无就业数据,仅趋势信号)【主角】", unk, 5)
    show("熟悉项(pass · 有就业信号)【配角】", pas, 3)
    show("探索池(fail · 非就业向,交飞轮)", fail, 3)
    print(f"\n统计: unknown={len(unk)} pass={len(pas)} fail={len(fail)}")
    print("结论: " + ("unknown 冒头 ✓" if unk else "unknown 为空 ✗ → gate/阈值/锚定源需校准"))
