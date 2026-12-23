"""trend_score(发现轨, v5 完整公式)。

trend_score = (0.45·growth + 0.45·adoption_growth + 0.10·community) × pulse_penalty
growth          = 桶内分位数(0.6·pct(v30) + 0.4·pct(a))
adoption_growth = 桶内分位数(dependents_growth_rate);缺失→download_growth_rate;再缺→0.3
community       = 桶内分位数(0.4·pct(unique_contributors) + 0.4·pct(issue_close_rate)
                  + 0.2·(1−响应时长归一化))
v30=(stars_t−stars_{t−30})/30; a=v7/v30; pulse=stars_last3d/stars_last30d
pulse>0.5 → ×0.7; pulse>0.7 → ×0.5

缺失/边界口径(均写入 REPORT.md):
- 分位数只在 7×4 桶内计算;同一桶内真实历史(v30/a)与冷启动代理分别成组计算分位数,
  不混用不同量纲。
- 桶内样本 n=1 时分位数取 0.5(保守中性,避免单样本被抬成 1.0);n=0 无分位数。
- 无 30d 快照时用「星/龄」冷启动代理,is_proxy=True 并在输出标记,不伪装成真增速。
- adoption 缺失:先回落 downloads_growth_rate;再缺回落到固定分 0.3(不参与分位数)。
- community 子项缺失:对应分位/归一化贡献按 0.0(保守);响应时长归一化=min(hours/168,1)。
- pulse 缺失(冷启动/无3d或30d快照)不施加惩罚(×1.0)。
"""
from datetime import datetime, timezone

from buckets import age_bucket, lang_bucket
from metrics import compute_growth_rate, compute_velocity_metrics

W_GROWTH = 0.45
W_ADOPTION = 0.45
W_COMMUNITY = 0.10
TREND_WEIGHT_KEYS = ("growth", "adoption_growth", "community")
DEFAULT_TREND_WEIGHTS = {"growth": W_GROWTH, "adoption_growth": W_ADOPTION,
                         "community": W_COMMUNITY}
GROWTH_W_V30 = 0.6
GROWTH_W_A = 0.4
COMMUNITY_W_CONTRIB = 0.4
COMMUNITY_W_CLOSE = 0.4
COMMUNITY_W_RESPONSE = 0.2
ADOPTION_FALLBACK = 0.3
SMALL_SAMPLE_PERCENTILE = 0.5
RESPONSE_NORM_CAP_HOURS = 168.0     # 7 天:响应时长达到 7d 视为归一化最差(贡献 0)
PULSE_PENALTY_MID = 0.7
PULSE_PENALTY_HIGH = 0.5
PULSE_MID_THRESHOLD = 0.5
PULSE_HIGH_THRESHOLD = 0.7


def pulse_penalty(pulse):
    """pulse>0.7→0.5;pulse>0.5→0.7;否则(含 None)1.0。边界严格大于。"""
    if pulse is None:
        return 1.0
    if pulse > PULSE_HIGH_THRESHOLD:
        return PULSE_PENALTY_HIGH
    if pulse > PULSE_MID_THRESHOLD:
        return PULSE_PENALTY_MID
    return 1.0


def _percentile_map(pairs):
    """pairs: [(idx, value)] (value 非 None) → {idx: pct}。

    n=0 → {};n=1 → 0.5;n>=2 → 升序 rank/n(并列按 idx 稳定排序,最高=1.0)。
    """
    n = len(pairs)
    if n == 0:
        return {}
    if n == 1:
        return {pairs[0][0]: SMALL_SAMPLE_PERCENTILE}
    ordered = sorted(pairs, key=lambda kv: (kv[1], kv[0]))
    return {idx: (rank + 1) / n for rank, (idx, _) in enumerate(ordered)}


def _tier2_value(row, tier2, key):
    if key in tier2 and tier2.get(key) is not None:
        return tier2.get(key)
    return row.get(key)


def _prev_adoption_value(history, field):
    """优先 t-30 快照;缺失则用最近一条 prior 快照。"""
    history = history or {}
    for key in ("s30", "adoption_prev"):
        snap = history.get(key)
        if isinstance(snap, dict) and snap.get(field) is not None:
            return snap.get(field)
    return None


def _parse_created(value):
    """解析 created_at;缺失/非法返回 None(跳过该行,不让一条坏数据终止整轮评分)。"""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def trend_score(repos, now, history_by_name=None, weights=None):
    """计算 v5 trend_score。返回可计算的行(顺序不变;缺/坏 created_at 的行被跳过)。

    输入 repo 为 Tier1 同构 dict,可选附带:
      - history: storage.load_repo_history() 的结果(或 history_by_name[full_name])
      - tier2: tier2.deep_dive_repo() 的结果
      - metrics: metrics.compute_velocity_metrics() 的结果(可选,自动补算)
    weights: 可选校准权重 {growth, adoption_growth, community};默认 v5 基线
      (0.45/0.45/0.10)。仅在显式启用离线校准时由调用方传入。
    """
    history_by_name = history_by_name or {}
    w_growth = float((weights or {}).get("growth", W_GROWTH))
    w_adoption = float((weights or {}).get("adoption_growth", W_ADOPTION))
    w_community = float((weights or {}).get("community", W_COMMUNITY))
    used_weights = {"growth": w_growth, "adoption_growth": w_adoption,
                    "community": w_community}
    rows = []
    for r in repos:
        created = _parse_created(r.get("created_at"))
        if created is None:
            continue      # 没有合法创建时间就无法算龄/分桶:跳过而非崩溃
        age_d = max((now - created).days, 1)
        stars = int(r.get("stargazers_count") or 0)
        forks = int(r.get("forks_count") or 0)
        lang = r.get("language")
        bucket = (lang_bucket(lang), age_bucket(created, now))
        history = r.get("history") or history_by_name.get(r["full_name"]) or {}
        tier2 = r.get("tier2") or {}
        m = r.get("metrics") or compute_velocity_metrics(stars, history)

        v30 = m.get("v30")
        v7 = m.get("v7")
        a = m.get("a")
        pulse = m.get("pulse")
        is_proxy = v30 is None

        row = {
            "full_name": r["full_name"], "lang": lang, "stars": stars, "forks": forks,
            "age_d": age_d, "velocity": stars / age_d,
            "bucket": bucket,
            "v30": v30, "v7": v7, "a": a, "pulse": pulse,
            "is_proxy": is_proxy,
            "proxy_source": "stars/age" if is_proxy else None,
            "tier2": tier2 or None,
        }
        # adoption 原始值:优先 dependents_growth_rate,回落 download_growth_rate
        dep_now = _tier2_value(r, tier2, "dependents")
        dl_now = _tier2_value(r, tier2, "downloads")
        dep_growth = compute_growth_rate(dep_now, _prev_adoption_value(history, "dependents"))
        dl_growth = compute_growth_rate(dl_now, _prev_adoption_value(history, "downloads"))
        if dep_growth is not None:
            adoption_raw, adoption_source = dep_growth, "dependents"
        elif dl_growth is not None:
            adoption_raw, adoption_source = dl_growth, "downloads"
        else:
            adoption_raw, adoption_source = None, "fallback_0.3"
        row["adoption_raw"] = adoption_raw
        row["adoption_source"] = adoption_source

        # community 原始输入
        row["_contributors"] = _tier2_value(r, tier2, "unique_contributors")
        row["_close_rate"] = _tier2_value(r, tier2, "issue_close_rate")
        row["_response_hours"] = _tier2_value(r, tier2, "issue_response_hours")
        rows.append(row)

    # 按桶分组,只在桶内计算分位数
    by_bucket = {}
    for idx, row in enumerate(rows):
        by_bucket.setdefault(row["bucket"], []).append(idx)

    for idxs in by_bucket.values():
        real = [i for i in idxs if not rows[i]["is_proxy"]]
        proxy = [i for i in idxs if rows[i]["is_proxy"]]

        # growth:真实历史组
        if real:
            pct_v30 = _percentile_map([(i, rows[i]["v30"]) for i in real
                                       if rows[i]["v30"] is not None])
            pct_a = _percentile_map([(i, rows[i]["a"]) for i in real
                                     if rows[i]["a"] is not None])
            for i in real:
                pv = pct_v30.get(i, 0.0)
                pa = pct_a.get(i)
                rows[i]["growth"] = (GROWTH_W_V30 * pv + GROWTH_W_A * pa) if pa is not None else pv
        # growth:冷启动代理组(星/龄)
        if proxy:
            pct_vel = _percentile_map([(i, rows[i]["velocity"]) for i in proxy])
            for i in proxy:
                rows[i]["growth"] = pct_vel.get(i, 0.0)

        # adoption_growth:桶内分位数,缺失回落固定 0.3
        pct_adopt = _percentile_map([(i, rows[i]["adoption_raw"]) for i in idxs
                                     if rows[i]["adoption_raw"] is not None])
        for i in idxs:
            rows[i]["adoption_growth"] = pct_adopt.get(i, ADOPTION_FALLBACK)

        # community:三个子项;缺失贡献 0.0(保守)
        pct_contrib = _percentile_map([(i, rows[i]["_contributors"]) for i in idxs
                                       if rows[i]["_contributors"] is not None])
        pct_close = _percentile_map([(i, rows[i]["_close_rate"]) for i in idxs
                                     if rows[i]["_close_rate"] is not None])
        for i in idxs:
            r = rows[i]
            contrib_part = pct_contrib.get(i, 0.0)
            close_part = pct_close.get(i, 0.0)
            hours = r["_response_hours"]
            if hours is not None:
                norm = min(max(float(hours), 0.0) / RESPONSE_NORM_CAP_HOURS, 1.0)
                response_part = 1.0 - norm
            else:
                response_part = 0.0
            r["community"] = (COMMUNITY_W_CONTRIB * contrib_part
                              + COMMUNITY_W_CLOSE * close_part
                              + COMMUNITY_W_RESPONSE * response_part)

    # 最终分与 penalty
    for row in rows:
        penalty = pulse_penalty(row["pulse"])
        row["pulse_penalty"] = penalty
        row["trend_score"] = (w_growth * row["growth"]
                              + w_adoption * row["adoption_growth"]
                              + w_community * row["community"]) * penalty
        row["pct"] = row["growth"]        # 向后兼容:旧输出/旧测试用 pct
        missing = []
        if row["is_proxy"]:
            missing.append("30d_stars_history")
        if row["adoption_raw"] is None:
            missing.append("adoption_growth")
        if row["_contributors"] is None:
            missing.append("unique_contributors")
        if row["_close_rate"] is None:
            missing.append("issue_close_rate")
        if row["_response_hours"] is None:
            missing.append("issue_response_hours")
        row["detail"] = {
            "growth_source": "proxy_stars_age" if row["is_proxy"] else "snapshot",
            "adoption_source": row["adoption_source"],
            "missing": missing,
            "trend_weights": dict(used_weights),
        }
        row.pop("_contributors", None)
        row.pop("_close_rate", None)
        row.pop("_response_hours", None)
    return rows
