"""gate(筛选轨):纯 demand 路由,热度(forks/stars)绝不参与。Phase 7 加 adoption 分支。"""
from datetime import datetime, timezone

STALE_DAYS = 30


def effective_demand(lang, market, now=None):
    """语言级市场信号 → 有效 demand;栈缺失 / 信号过期(>30d)一律 unknown。"""
    now = now or datetime.now(timezone.utc)
    sig = market.get(lang or "")
    if not isinstance(sig, dict):
        return "unknown"
    lv = sig.get("level", "unknown")
    updated = sig.get("updated_at") or ""
    if not updated:
        return "unknown"
    try:
        upd = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    if upd.tzinfo is None:
        upd = upd.replace(tzinfo=timezone.utc)
    if (now - upd).days > STALE_DAYS:
        return "unknown"
    return lv


def gate(row, market, now=None):
    lv = effective_demand(row.get("lang"), market, now)
    # demand(就业信号)与 adoption(forks 热度)是正交的:热度不能抬升路由。
    if lv == "declining":
        return "fail"
    if lv in ("rising", "neutral"):
        return "pass"
    return "unknown"
