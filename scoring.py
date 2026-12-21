"""trend_score(发现轨)。当前阶段保留 MVP 星/龄桶内分位数,Phase 6 升级为 v5 完整公式。"""
from datetime import datetime

from buckets import age_bucket, lang_bucket


def trend_score(repos, now):
    rows = []
    for r in repos:
        created = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
        age_d = max((now - created).days, 1)
        rows.append({
            "full_name": r["full_name"], "lang": r["language"],
            "stars": r["stargazers_count"], "forks": r["forks_count"],
            "age_d": age_d,
            "velocity": r["stargazers_count"] / age_d,   # 冷启动代理:星/龄
            "bucket": (lang_bucket(r["language"]), age_bucket(created, now)),
        })
    buckets = {}
    for row in rows:
        buckets.setdefault(row["bucket"], []).append(row)
    for items in buckets.values():
        items.sort(key=lambda x: x["velocity"])
        n = len(items)
        for i, it in enumerate(items):
            it["pct"] = (i + 1) / n
    return rows
