"""gate(筛选轨):纯 demand 路由,热度(forks/stars)绝不参与。

demand 由两部分组成:
  - JD 提及信号:market_signal_table 的语言级 level(rising/neutral/declining)
  - 生产采用证据:绝对 dependents / downloads ≥ 门槛(可配置,默认待校准)
规则:
  语言不在 market(未覆盖) 或 updated_at 过期(>30d) → unknown
  demand ∈ {rising, neutral} 或 生产采用 ≥ 门槛 → pass
  demand = declining 且 无生产采用 → fail
  其余 → unknown

注意:unknown 有两种来源——`stack_missing`(seed 没写这个语言,覆盖率问题,
不等于项目质量)与 `stack_stale`(有信号但过期)。两者都降级为 unknown,
并分别写入 gate_detail.reason,便于统计「unknown 冒头」里多少是覆盖率缺口。
"""
from datetime import datetime, timezone

from config import (DEFAULT_ADOPTION_MIN_DEPENDENTS, DEFAULT_ADOPTION_MIN_DOWNLOADS,
                    DEFAULT_STALE_DAYS)

STALE_DAYS = DEFAULT_STALE_DAYS          # 默认值;可用 config.stale_days / TREND_AGENT_STALE_DAYS 覆盖


def stale_days_of(config):
    """从 config(对象/dict/None)取过期阈值,默认 STALE_DAYS。"""
    return _threshold(config, "stale_days", STALE_DAYS)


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


def _lookup_signal(lang, market):
    """按语言查市场信号:精确匹配优先,其次大小写/首尾空白不敏感(容忍 'rust'/'Rust' 漂移)。"""
    if not isinstance(market, dict) or not lang:
        return None
    sig = market.get(lang)
    if sig is not None:
        return sig
    key = str(lang).strip().lower()
    for k, v in market.items():
        if isinstance(k, str) and k.strip().lower() == key:
            return v
    return None


def demand_state(lang, market, now=None, stale_days=STALE_DAYS):
    """语言级市场信号状态:返回 `missing`(seed 无此语言)/`stale`(信号过期或不可用)/ level 本身。"""
    now = now or datetime.now(timezone.utc)
    sig = _lookup_signal(lang, market)
    if not isinstance(sig, dict):
        return "missing"
    lv = sig.get("level", "unknown")
    updated = sig.get("updated_at") or ""
    if not updated:
        return "stale"
    try:
        upd = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
    except ValueError:
        return "stale"
    if upd.tzinfo is None:
        upd = upd.replace(tzinfo=timezone.utc)
    if (now - upd).days > stale_days:
        return "stale"
    return lv


def effective_demand(lang, market, now=None, stale_days=STALE_DAYS):
    """语言级市场信号 → 有效 demand;栈缺失 / 信号过期(>stale_days)一律 unknown。"""
    state = demand_state(lang, market, now, stale_days)
    if state in ("missing", "stale"):
        return "unknown"
    return state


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
    state = demand_state(row.get("lang"), market, now, stale_days_of(config))
    lv = "unknown" if state in ("missing", "stale") else state
    ev = adoption_evidence(row, config)
    if state == "missing":
        route, reason = "unknown", "stack_missing"
    elif state == "stale":
        route, reason = "unknown", "stack_stale"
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
