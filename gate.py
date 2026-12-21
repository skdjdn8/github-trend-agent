"""gate(筛选轨):纯 demand 路由,热度(forks/stars)绝不参与。

demand 由两部分组成:
  - JD 提及信号:market_signal_table 的语言级 level(rising/neutral/declining)
  - 生产采用证据:绝对 dependents / downloads ≥ 门槛(可配置,默认待校准)
规则:
  栈缺失 或 updated_at 过期(>30d) → unknown
  demand ∈ {rising, neutral} 或 生产采用 ≥ 门槛 → pass
  demand = declining 且 无生产采用 → fail
  其余 → unknown
"""
from datetime import datetime, timezone

from config import DEFAULT_ADOPTION_MIN_DEPENDENTS, DEFAULT_ADOPTION_MIN_DOWNLOADS

STALE_DAYS = 30


def _threshold(config, name, default):
    if config is None:
        return default
    if isinstance(config, dict):
        val = config.get(name, default)
    else:
        val = getattr(config, name, default)
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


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


def _row_value(row, tier2, key):
    v = row.get(key)
    if v is not None:
        return v
    if isinstance(tier2, dict):
        return tier2.get(key)
    return None


def adoption_evidence(row, config=None):
    """生产采用证据:只看 dependents/downloads,绝不看 forks/stars。"""
    tier2 = row.get("tier2") or {}
    dependents = _row_value(row, tier2, "dependents")
    downloads = _row_value(row, tier2, "downloads")
    min_dep = _threshold(config, "adoption_min_dependents", DEFAULT_ADOPTION_MIN_DEPENDENTS)
    min_dl = _threshold(config, "adoption_min_downloads", DEFAULT_ADOPTION_MIN_DOWNLOADS)
    dep_ok = dependents is not None and dependents >= min_dep
    dl_ok = downloads is not None and downloads >= min_dl
    reasons = []
    if dep_ok:
        reasons.append(f"dependents>={min_dep}")
    if dl_ok:
        reasons.append(f"downloads>={min_dl}")
    return {
        "dependents": dependents,
        "downloads": downloads,
        "min_dependents": min_dep,
        "min_downloads": min_dl,
        "adopted": dep_ok or dl_ok,
        "reasons": reasons,
    }


def gate_detail(row, market, now=None, config=None):
    """返回 {route, demand, adopted, adoption, reason}。forks 不参与任何分支。"""
    lv = effective_demand(row.get("lang"), market, now)
    ev = adoption_evidence(row, config)
    if lv == "unknown":
        route, reason = "unknown", "stack_missing_or_stale"
    elif lv in ("rising", "neutral"):
        route, reason = "pass", f"demand_{lv}"
    elif lv == "declining":
        if ev["adopted"]:
            route, reason = "pass", "declining_with_adoption"
        else:
            route, reason = "fail", "declining_no_adoption"
    else:
        route, reason = "unknown", f"demand_{lv}"
    return {"route": route, "demand": lv, "adopted": ev["adopted"],
            "adoption": ev, "reason": reason}


def gate(row, market, now=None, config=None):
    return gate_detail(row, market, now, config)["route"]
