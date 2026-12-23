"""流水线编排辅助:快照落库、历史读取(供真实运行与离线端到端复用)。"""
from datetime import datetime, timezone

import buckets
import storage


def parse_created_at(value):
    """解析 created_at;缺失/非法返回 None(不抛异常,避免一条坏数据拖垮整轮)。"""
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


def drop_invalid_created_at(rows):
    """拆出缺/坏 created_at 的行:返回 (有效行, 被跳过的 full_name 列表)。"""
    valid, bad = [], []
    for r in rows:
        if parse_created_at(r.get("created_at")) is None:
            bad.append(r.get("full_name"))
        else:
            valid.append(r)
    return valid, bad


def record_tier1(conn, rows, now, tier2_by_name=None):
    """把 Tier1 元数据 upsert 到 repos,并写今日 snapshot。返回 {full_name: repo_id}。"""
    date = now.strftime("%Y-%m-%d")
    tier2_by_name = tier2_by_name or {}
    repo_ids = {}
    for r in rows:
        created = parse_created_at(r.get("created_at"))
        if created is None:
            continue      # 缺/坏 created_at 的行无法分桶/算龄,跳过(调用方负责提示)
        rid = storage.upsert_repo(conn, {
            "full_name": r["full_name"],
            "github_id": r.get("id"),
            "lang": r.get("language"),
            "lang_bucket": buckets.lang_bucket(r.get("language")),
            "age_bucket": buckets.age_bucket(created, now),
            "created_at": r.get("created_at"),
            "description": r.get("description"),
            "stars": r.get("stargazers_count"),
            "forks": r.get("forks_count"),
        })
        tier2 = tier2_by_name.get(r["full_name"])
        storage.write_snapshot(
            conn, rid, date,
            stars=r.get("stargazers_count"),
            forks=r.get("forks_count"),
            meta={"pushed_at": r.get("pushed_at"), "topics": r.get("topics") or []},
            tier2=tier2,
        )
        repo_ids[r["full_name"]] = rid
    return repo_ids


def load_histories(conn, rows, now):
    """读取每个 repo 的历史快照(t-30/t-7/t-3 与 adoption_prev)。"""
    date = now.strftime("%Y-%m-%d")
    out = {}
    for r in rows:
        repo = storage.get_repo(conn, r["full_name"])
        if repo:
            out[r["full_name"]] = storage.load_repo_history(conn, repo["id"], date)
    return out


def persist_scores(conn, scored, date):
    """把 v5 评分/路由写到 scores,并回写 repos 的 trend_score/gate_result。

    真实链路和离线链路共用,避免两条路径的持久化口径漂移。
    返回实际写入的仓库数。
    """
    persisted = 0
    for r in scored:
        repo = storage.get_repo(conn, r["full_name"])
        if not repo:
            continue
        storage.upsert_repo(conn, {
            "full_name": r["full_name"],
            "trend_score": r["trend_score"],
            "gate_result": r["route"],
        })
        storage.write_score(conn, repo["id"], date, r)
        persisted += 1
    return persisted
