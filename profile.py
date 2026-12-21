"""用户画像(v5 ⑥):从 labels/watchlist 可解释推导语言/技术栈偏好、探索预算与行为统计。

边界:
  - 画像只影响排序/推送(daily familiar/explore 的少量 boost 与探索预算上限),绝不参与 gate;
    gate 仍只认 demand + 生产采用,画像为空时行为与 M2b 完全一致。
  - 画像由本地 labels/watchlist 规则推导,来源如实记录(含 offline_fixture 等);
    不是真实大样本用户画像,不得对外声称。
  - 持久化在 profiles 表 key=user_profile。
"""
import json
from datetime import datetime, timezone

import buckets
import config
import storage

PROFILE_KEY = "user_profile"
PROFILE_VERSION = 1
SIGNAL_WEIGHTS = {"up": 1.0, "star": 1.0, "down": -1.0}
WATCHLIST_LANG_WEIGHT = 0.5
BOOST_LANG_SCALE = 1.2      # 语言偏好对 quality 排序的最大 boost(±1.2)
BOOST_BUCKET_SCALE = 0.6    # 语言桶偏好对 quality 排序的最大 boost(±0.6)
WEIGHT_NORM_CAP = 3.0       # 原始权重归一化上限(|w|/3 截断到 [-1,1])
FIXTURE_KEYWORDS = ("fixture", "mock", "offline")


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def get_profile(conn):
    prof = storage.get_profile(conn, PROFILE_KEY)
    return prof if isinstance(prof, dict) else None


def _is_fixture_source(source):
    s = str(source or "").lower()
    return any(k in s for k in FIXTURE_KEYWORDS)


def _budget_bounds(cfg):
    cfg = cfg or config.AgentConfig()
    return int(cfg.flywheel_explore_budget_min), int(cfg.flywheel_explore_budget_max)


def _base_explore_budget(positive, negative, cfg):
    cfg = cfg or config.AgentConfig()
    base = int(cfg.explore_budget_default)
    lo, hi = _budget_bounds(cfg)
    total = positive + negative
    neg_ratio = (negative / total) if total else 0.0
    if total >= 4 and neg_ratio > 0.5:
        base -= 1
    elif positive >= 5 and neg_ratio <= 0.2:
        base += 1
    return int(_clamp(base, lo, hi))


def rebuild_profile(conn, cfg=None, source="derived"):
    """从 labels + active watchlist 重新推导画像并持久化;保留飞轮调整量。"""
    cfg = cfg or config.AgentConfig()
    existing = get_profile(conn) or {}
    rows = conn.execute(
        "SELECT l.id, l.date, l.feedback, l.dwell_ms, l.source, l.repo_id, "
        "r.full_name, r.lang, r.lang_bucket FROM labels l JOIN repos r ON r.id = l.repo_id "
        "ORDER BY l.date, l.id"
    ).fetchall()
    wl_rows = conn.execute(
        "SELECT w.repo_id, w.added_at, r.full_name, r.lang, r.lang_bucket "
        "FROM watchlist w JOIN repos r ON r.id = w.repo_id WHERE w.active = 1"
    ).fetchall()

    counts = {"up": 0, "down": 0, "star": 0}
    sources = {}
    dwells = []
    lang_weights, bucket_weights = {}, {}
    for r in rows:
        sig = r["feedback"]
        if sig not in counts:
            continue
        counts[sig] += 1
        src = r["source"] or "-"
        sources[src] = sources.get(src, 0) + 1
        if r["dwell_ms"] is not None:
            dwells.append(int(r["dwell_ms"]))
        w = SIGNAL_WEIGHTS[sig]
        lang = r["lang"]
        if lang:
            lang_weights[lang] = lang_weights.get(lang, 0.0) + w
        bucket = r["lang_bucket"] or (buckets.lang_bucket(lang) if lang else None)
        if bucket:
            bucket_weights[bucket] = bucket_weights.get(bucket, 0.0) + w
    for r in wl_rows:
        lang = r["lang"]
        if lang:
            lang_weights[lang] = lang_weights.get(lang, 0.0) + WATCHLIST_LANG_WEIGHT
        bucket = r["lang_bucket"] or (buckets.lang_bucket(lang) if lang else None)
        if bucket:
            bucket_weights[bucket] = bucket_weights.get(bucket, 0.0) + WATCHLIST_LANG_WEIGHT

    positive = counts["up"] + counts["star"]
    negative = counts["down"]
    base_budget = _base_explore_budget(positive, negative, cfg)
    adjustment = int(existing.get("explore_budget_adjustment", 0) or 0)
    lo, hi = _budget_bounds(cfg)
    effective_budget = int(_clamp(base_budget + adjustment, lo, hi))

    preferred_langs = [k for k, v in sorted(lang_weights.items(), key=lambda kv: (-kv[1], kv[0]))
                       if v > 0][:3]
    preferred_buckets = [k for k, v in sorted(bucket_weights.items(), key=lambda kv: (-kv[1], kv[0]))
                         if v > 0][:3]
    fixture_sources = sorted(s for s in sources if _is_fixture_source(s))
    has_fixture = bool(fixture_sources)
    data_quality = {
        "label_count": len(rows),
        "sources": sources,
        "fixture_like_sources": fixture_sources,
        "contains_fixture_samples": has_fixture,
        "note": ("画像来自本地 labels/watchlist 的规则推导,不是真实大样本用户画像;"
                 f"样本数={len(rows)}"
                 + (f"; 含 fixture/mock 来源 {fixture_sources},不得当作真实用户反馈" if has_fixture else "")),
    }
    prof = {
        "version": PROFILE_VERSION,
        "updated_at": _utc_now_iso(),
        "source": source,
        "label_count": len(rows),
        "watchlist_count": len(wl_rows),
        "behavior": {
            "up": counts["up"], "down": counts["down"], "star": counts["star"],
            "positive": positive, "negative": negative,
            "avg_dwell_ms": round(sum(dwells) / len(dwells), 1) if dwells else None,
            "sources": sources,
        },
        "language_weights": {k: round(v, 3) for k, v in sorted(lang_weights.items())},
        "lang_bucket_weights": {k: round(v, 3) for k, v in sorted(bucket_weights.items())},
        "preferred_langs": preferred_langs,
        "preferred_lang_buckets": preferred_buckets,
        "explore_budget_base": base_budget,
        "explore_budget_adjustment": adjustment,
        "explore_budget": effective_budget,
        "explore_budget_bounds": [lo, hi],
        "budget_history": existing.get("budget_history") or [],
        "rules": {
            "signal_weights": dict(SIGNAL_WEIGHTS),
            "watchlist_lang_weight": WATCHLIST_LANG_WEIGHT,
            "base_budget": (f"默认 {cfg.explore_budget_default};负向占比>0.5且样本>=4 → -1;"
                            f"正向>=5且负向占比<=0.2 → +1;范围[{lo},{hi}]"),
            "flywheel_adjustment": "飞轮淘汰关注池项目时下调 explore_budget_adjustment(有上下限)",
            "personalization_scope": "仅 daily familiar/explore 排序少量 boost 与探索配额上限;不参与 gate",
        },
        "data_quality": data_quality,
    }
    storage.set_profile(conn, PROFILE_KEY, prof)
    return prof


def _normalize_weight(w):
    if w is None:
        return 0.0
    return _clamp(float(w) / WEIGHT_NORM_CAP, -1.0, 1.0)


def boost_for_row(row, prof):
    """画像对单行的排序 boost(仅排序用,绝不进 gate)。画像为空返回 0.0。"""
    if not prof:
        return 0.0
    lang = row.get("lang")
    bucket = row.get("lang_bucket") or row.get("bucket")
    if isinstance(bucket, (list, tuple)):
        bucket = bucket[0] if bucket else None
    lw = (prof.get("language_weights") or {}).get(lang)
    bw = (prof.get("lang_bucket_weights") or {}).get(bucket)
    return round(BOOST_LANG_SCALE * _normalize_weight(lw)
                 + BOOST_BUCKET_SCALE * _normalize_weight(bw), 4)


def explore_quota(cfg_quota, prof):
    """探索配额:画像存在且给出 explore_budget 时取 min(cfg 配额, 画像预算);否则与 M2b 一致。"""
    if not prof or prof.get("explore_budget") is None:
        return max(int(cfg_quota), 0)
    return max(min(int(cfg_quota), int(prof["explore_budget"])), 0)


def adjust_explore_budget(conn, delta, cfg=None, reason=None):
    """飞轮调整探索预算(有上下限);返回 {"before","after","adjustment","bounds"}。"""
    cfg = cfg or config.AgentConfig()
    prof = get_profile(conn) or rebuild_profile(conn, cfg)
    lo, hi = _budget_bounds(cfg)
    before = int(prof.get("explore_budget", cfg.explore_budget_default))
    adj = int(prof.get("explore_budget_adjustment", 0) or 0) + int(delta)
    base = int(prof.get("explore_budget_base", cfg.explore_budget_default))
    after = int(_clamp(base + adj, lo, hi))
    prof["explore_budget_adjustment"] = adj
    prof["explore_budget"] = after
    prof["updated_at"] = _utc_now_iso()
    hist = list(prof.get("budget_history") or [])
    hist.append({"at": _utc_now_iso(), "delta": int(delta), "reason": reason,
                 "before": before, "after": after})
    prof["budget_history"] = hist[-20:]
    storage.set_profile(conn, PROFILE_KEY, prof)
    return {"before": before, "after": after, "adjustment": adj, "bounds": [lo, hi]}


def _parse_value(raw):
    s = str(raw).strip()
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return s


def set_fields(conn, pairs, cfg=None):
    """手工 set 入口:--profile-set k=v ...;合并进现有画像(不存在则先推导)。"""
    cfg = cfg or config.AgentConfig()
    prof = get_profile(conn) or rebuild_profile(conn, cfg)
    allowed = {"preferred_langs", "preferred_lang_buckets", "language_weights",
               "lang_bucket_weights", "explore_budget_base", "note"}
    updated = {}
    for pair in pairs or []:
        if "=" not in str(pair):
            raise ValueError(f"--profile-set 需要 key=value,得到 {pair!r}")
        key, raw = str(pair).split("=", 1)
        key = key.strip()
        if key not in allowed:
            raise ValueError(f"--profile-set 不支持的键: {key}(允许 {sorted(allowed)})")
        updated[key] = _parse_value(raw)
    prof.update(updated)
    if "explore_budget_base" in updated:
        lo, hi = _budget_bounds(cfg)
        prof["explore_budget_base"] = int(updated["explore_budget_base"])
        prof["explore_budget"] = int(_clamp(
            prof["explore_budget_base"] + int(prof.get("explore_budget_adjustment", 0) or 0), lo, hi))
    prof["source"] = "manual_set"
    prof["updated_at"] = _utc_now_iso()
    prof["manual_fields"] = sorted(set(prof.get("manual_fields") or []) | set(updated.keys()))
    storage.set_profile(conn, PROFILE_KEY, prof)
    return prof


def import_profile(conn, path, cfg=None):
    """导入画像 JSON(覆盖式合并);用于手工/外部画像输入。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("画像 JSON 必须是对象")
    cfg = cfg or config.AgentConfig()
    prof = get_profile(conn) or rebuild_profile(conn, cfg)
    allowed = {"preferred_langs", "preferred_lang_buckets", "language_weights",
               "lang_bucket_weights", "explore_budget_base", "explore_budget", "note"}
    for k in allowed:
        if k in data:
            prof[k] = data[k]
    lo, hi = _budget_bounds(cfg)
    if "explore_budget" in data and "explore_budget_base" not in data:
        prof["explore_budget_base"] = int(data["explore_budget"]) - int(
            prof.get("explore_budget_adjustment", 0) or 0)
    prof["explore_budget_base"] = int(_clamp(int(prof.get("explore_budget_base",
                                                         cfg.explore_budget_default)), lo, hi))
    prof["explore_budget"] = int(_clamp(
        prof["explore_budget_base"] + int(prof.get("explore_budget_adjustment", 0) or 0), lo, hi))
    prof["source"] = "imported"
    prof["updated_at"] = _utc_now_iso()
    prof["imported_fields"] = sorted(k for k in allowed if k in data)
    storage.set_profile(conn, PROFILE_KEY, prof)
    return prof
