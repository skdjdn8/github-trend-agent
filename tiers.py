"""数据采集层:Tier0 查询集合/预算/桶配额选择、Tier1 GraphQL 批量 + REST 回退。"""
import json
import re
import urllib.parse
from datetime import timedelta

import github_api
from buckets import AGE_BUCKET_NAMES, LANG_BUCKET_NAMES, lang_bucket

GRAPHQL_URL = "https://api.github.com/graphql"

EXCLUDE_RE = re.compile(r"\b(awesome|interview)\b", re.I)

DEFAULT_WINDOW_DAYS = 90
DEFAULT_PUSHED_DAYS = 7
MIN_STARS = 200
DEFAULT_SEARCH_MAX_QUERIES = 10      # 未认证 Search 10/min
AUTH_SEARCH_MAX_QUERIES = 30
DEFAULT_MIN_PER_LANG_BUCKET = 2

# 每个语言桶对应的 GitHub 语言限定符(共 9 条查询;未认证 10/min 内可覆盖全部 7 桶)
LANG_BUCKET_QUERY_SUFFIXES = {
    "JS/TS": ["language:TypeScript", "language:JavaScript"],
    "Rust": ["language:Rust"],
    "Go": ["language:Go"],
    "Python/ML": ["language:Python"],
    "JVM": ["language:Java"],
    "C/C++/系统": ["language:C", "language:C++"],
    "其他": [""],                     # 不带语言限定,兜底覆盖其他语言
}


def is_excluded(it):
    if it.get("fork"):
        return True
    hay = " ".join([it.get("full_name") or "", it.get("description") or "",
                    " ".join(it.get("topics") or [])])
    return bool(EXCLUDE_RE.search(hay))


def base_query(now, window_days=DEFAULT_WINDOW_DAYS):
    """v5 默认窗口 created<=90d(created:>=now-90d)、pushed<=7d、stars>=200。"""
    if window_days < 1:
        raise ValueError("window_days 必须 >= 1")
    d_created = (now - timedelta(days=window_days)).strftime("%Y-%m-%d")
    d_pushed = (now - timedelta(days=DEFAULT_PUSHED_DAYS)).strftime("%Y-%m-%d")
    return f"created:>={d_created} pushed:>={d_pushed} stars:>={MIN_STARS}"


def reachable_age_buckets(window_days=DEFAULT_WINDOW_DAYS):
    """给定 created 窗口,哪些年龄桶可能有样本。

    默认 90d 窗口只覆盖 0-30d/30-90d;90-180d 桶需 window_days>90,
    >=180d 桶需 window_days>180。默认行为不静默改变。
    """
    if window_days <= 90:
        return AGE_BUCKET_NAMES[:2]
    if window_days <= 180:
        return AGE_BUCKET_NAMES[:3]
    return list(AGE_BUCKET_NAMES)


def build_queries(now, window_days=DEFAULT_WINDOW_DAYS):
    """构造覆盖 7 语言桶的查询集合:[{query, lang_bucket}]。"""
    base = base_query(now, window_days)
    out = []
    for bucket in LANG_BUCKET_NAMES:
        for suffix in LANG_BUCKET_QUERY_SUFFIXES.get(bucket, [""]):
            q = (base + " " + suffix).strip()
            out.append({"query": q, "lang_bucket": bucket})
    return out


def plan_queries(now, window_days=DEFAULT_WINDOW_DAYS, max_queries=None, token=False,
                 search_remaining=None):
    """在 Search 额度内规划查询;超出预算的查询被跳过(不突破未认证 10/min)。"""
    queries = build_queries(now, window_days)
    if max_queries is None:
        max_queries = AUTH_SEARCH_MAX_QUERIES if token else DEFAULT_SEARCH_MAX_QUERIES
    budget = max(int(max_queries), 0)
    if search_remaining is not None:
        try:
            budget = min(budget, max(int(search_remaining), 0))
        except (TypeError, ValueError):
            pass
    return queries[:budget]


def search_queries(now, window_days=DEFAULT_WINDOW_DAYS):
    return [p["query"] for p in build_queries(now, window_days)]


def tier0_search(token, now, fetch=None, queries=None, window_days=DEFAULT_WINDOW_DAYS,
                 budget=None):
    """执行 T0 查询;客户端过滤 fork/awesome/interview,逐查询打印 total_count。"""
    fetch = fetch or github_api.gh_get
    if queries is None:
        plan = plan_queries(now, window_days, max_queries=budget, token=bool(token))
        query_strings = [p["query"] for p in plan]
    else:
        query_strings = [
            q["query"] if isinstance(q, dict) else q for q in queries
        ]
    out, seen = [], set()
    if not query_strings:
        print("T0 搜索预算不足: 0 条查询可执行(检查 Search 额度或 --window-days)")
        return out
    for q in query_strings:
        url = "https://api.github.com/search/repositories?q=" + urllib.parse.quote(q) + "&sort=stars&per_page=30"
        data = fetch(url, token)
        items = data.get("items", [])
        print(f"T0 查询: total_count={data.get('total_count')} got={len(items)} q={q}")
        for it in items:
            if is_excluded(it) or it["full_name"] in seen:
                continue
            seen.add(it["full_name"])
            out.append(it)
    return out


def _sort_key(it):
    try:
        stars = int(it.get("stargazers_count") or 0)
    except (TypeError, ValueError):
        stars = 0
    return (-stars, str(it.get("full_name") or ""))


def bucket_counts(items):
    counts = {b: 0 for b in LANG_BUCKET_NAMES}
    for it in items:
        counts[lang_bucket(it.get("language"))] += 1
    return counts


def quota_shortfalls(items, min_per_lang_bucket=DEFAULT_MIN_PER_LANG_BUCKET):
    """返回未达配额的语言桶 -> 缺口数(只含缺口>0)。"""
    counts = bucket_counts(items)
    return {
        b: min_per_lang_bucket - c
        for b, c in counts.items()
        if c < min_per_lang_bucket
    }


def select_candidates(candidates, n, now=None, min_per_lang_bucket=DEFAULT_MIN_PER_LANG_BUCKET):
    """桶配额选择:先保证每个语言桶 ≥min_per_lang_bucket(有样本时),再按 stars 全局补足到 n。

    - 去重 full_name,过滤 excluded;
    - 任何桶样本不足时取现有样本,不伪造;
    - 桶内排序 stars 降序(并列按 full_name),结果确定。
    """
    n = max(int(n), 0)
    if n == 0:
        return []
    dedup = {}
    for it in candidates:
        name = it.get("full_name")
        if not name or name in dedup or is_excluded(it):
            continue
        dedup[name] = it
    groups = {b: [] for b in LANG_BUCKET_NAMES}
    for it in dedup.values():
        groups[lang_bucket(it.get("language"))].append(it)
    for items in groups.values():
        items.sort(key=_sort_key)

    selected, picked = [], set()
    # 第一轮:每语言桶配额(按固定桶顺序,受 n 上限约束)
    for b in LANG_BUCKET_NAMES:
        for it in groups[b][:min_per_lang_bucket]:
            if len(selected) >= n:
                break
            selected.append(it)
            picked.add(it["full_name"])
        if len(selected) >= n:
            break
    # 第二轮:剩余名额按 stars 全局补齐
    if len(selected) < n:
        rest = [it for it in dedup.values() if it["full_name"] not in picked]
        rest.sort(key=_sort_key)
        for it in rest[: n - len(selected)]:
            selected.append(it)
            picked.add(it["full_name"])
    return selected


def tier1_meta(full_name, token, fetch=None):
    fetch = fetch or github_api.gh_get
    return fetch(f"https://api.github.com/repos/{full_name}", token)


# ---------------- Tier1: GraphQL 批量元数据 ----------------
_GRAPHQL_REPO_FIELDS = """
    databaseId
    nameWithOwner
    description
    url
    createdAt
    pushedAt
    stargazerCount
    forkCount
    isFork
    primaryLanguage { name }
    licenseInfo { spdxId }
    repositoryTopics(first: 20) { nodes { topic { name } } }
"""


def _chunks(seq, size):
    size = max(int(size), 1)
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def build_graphql_query(full_names):
    """构造批量 repository(owner,name) 别名查询。返回 (query, alias_map)。"""
    if not full_names:
        raise ValueError("full_names 不能为空")
    alias_map = {}
    parts = []
    for i, full in enumerate(full_names):
        if not isinstance(full, str) or "/" not in full:
            raise ValueError(f"非法 repo full_name: {full!r}")
        owner, name = full.split("/", 1)
        if not owner or not name:
            raise ValueError(f"非法 repo full_name: {full!r}")
        alias = f"r{i}"
        alias_map[alias] = full
        parts.append(
            f"  {alias}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
            f"{{{_GRAPHQL_REPO_FIELDS}  }}"
        )
    query = "query {\n" + "\n".join(parts) + "\n}"
    return query, alias_map


def _normalize_graphql_repo(node, fallback_full_name=None):
    topics = []
    rt = node.get("repositoryTopics")
    if isinstance(rt, dict):
        for n in rt.get("nodes") or []:
            if isinstance(n, dict) and isinstance(n.get("topic"), dict):
                t = n["topic"].get("name")
                if t:
                    topics.append(t)
    lang = node.get("primaryLanguage")
    license_info = node.get("licenseInfo")
    return {
        "id": node.get("databaseId"),
        "full_name": node.get("nameWithOwner") or fallback_full_name,
        "description": node.get("description"),
        "html_url": node.get("url"),
        "created_at": node.get("createdAt"),
        "pushed_at": node.get("pushedAt"),
        "stargazers_count": node.get("stargazerCount"),
        "forks_count": node.get("forkCount"),
        "fork": bool(node.get("isFork")),
        "language": lang.get("name") if isinstance(lang, dict) else None,
        "topics": topics,
        "license": license_info.get("spdxId") if isinstance(license_info, dict) else None,
        "_source": "graphql",
    }


def parse_graphql_response(payload, alias_map):
    """解析 GraphQL 响应为 REST 同构字段。返回 {repos, errors};局部失败不丢整批。"""
    repos, errors = [], []
    if not isinstance(payload, dict):
        return {"repos": repos,
                "errors": [{"full_name": None, "message": "invalid graphql payload"}]}
    for e in payload.get("errors") or []:
        if isinstance(e, dict):
            errors.append({"full_name": None, "message": e.get("message") or str(e),
                           "path": e.get("path")})
        else:
            errors.append({"full_name": None, "message": str(e)})
    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}
    for alias, full_name in alias_map.items():
        node = data.get(alias)
        if not isinstance(node, dict):
            errors.append({"full_name": full_name, "message": "missing in graphql response"})
            continue
        repos.append(_normalize_graphql_repo(node, fallback_full_name=full_name))
    return {"repos": repos, "errors": errors}


def tier1_graphql(full_names, token, post=None, batch_size=20):
    """GraphQL 批量拉取 Tier1 元数据。post 可注入用于离线测试。"""
    post = post or github_api.gh_post
    repos, errors = [], []
    for batch in _chunks(list(full_names), batch_size):
        query, alias_map = build_graphql_query(batch)
        payload = post(GRAPHQL_URL, token, {"query": query})
        res = parse_graphql_response(payload, alias_map)
        repos.extend(res["repos"])
        errors.extend(res["errors"])
    return {"repos": repos, "errors": errors}


def tier1_rest(full_names, token, fetch=None, sleep_fn=None):
    """REST 回退路径:逐 repo 拉取元数据;遇 core 限流立即中止。

    fetch(full_name, token) -> repo dict;默认走 GitHub REST GET /repos/{full_name}。
    """
    if fetch is None:
        def fetch(full, tk):
            return github_api.gh_get(f"https://api.github.com/repos/{full}", tk)
    repos, errors = [], []
    for full in full_names:
        try:
            repos.append(fetch(full, token))
            if sleep_fn:
                sleep_fn(0.5)
        except github_api.GhError as e:
            errors.append({"full_name": full, "message": str(e), "status": e.status,
                           "remaining": e.remaining})
            if e.status in (403, 429) and e.remaining == "0":
                errors.append({"full_name": None, "aborted": True,
                               "message": "检测到 core 限流,中止 Tier1 剩余请求"})
                break
        except Exception as e:
            errors.append({"full_name": full, "message": str(e)})
    return {"repos": repos, "errors": errors}


def tier1_fetch(full_names, token, post=None, fetch=None, sleep_fn=None, batch_size=20):
    """有 token 走 GraphQL 批量;无 token 走 REST 回退。"""
    if token:
        return tier1_graphql(full_names, token, post=post, batch_size=batch_size)
    return tier1_rest(full_names, token, fetch=fetch, sleep_fn=sleep_fn)
