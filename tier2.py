"""Tier2 深挖层:contributors / commits / issues / releases / README / dependents。

数据源缺失一律返回 None(并在 missing 列表标记),不用 0 伪造。
所有网络函数支持注入 fetch(url, token) 以便离线 fixture 测试。
"""
import base64
import hashlib
import urllib.parse
from datetime import datetime, timedelta, timezone

import adapters
import github_api

API = "https://api.github.com"
TIER2_FIELDS = [
    "unique_contributors", "commits_30d", "issues_total", "issue_close_rate",
    "issue_response_hours", "release_count", "downloads", "readme_chars",
    "dependents",
]
# 供 LLM 缓存 key 使用的元数据(缺失为 None,不参与 missing 展示口径之外的伪造)
CACHE_META_FIELDS = ["readme_sha", "latest_commit_sha"]
# 每个 repo 的基础 GitHub REST 调用数(contributors/commits/issues/releases/readme)。
# 注意:contributors/commits/issues 会按需翻页(每页 100),所以真实调用数可能 >5;
# deep_dive_many 的预算按这个基础值做粗略估计,精确限流保护由 gh_rate_limit 预检兜底。
GITHUB_CALLS_PER_REPO = 5


def _missing(error=None, **extra):
    out = {"value": None, "status": "missing", "error": error}
    out.update(extra)
    return out


def _ok(value, **extra):
    out = {"value": value, "status": "ok", "error": None}
    out.update(extra)
    return out


def _call(url, token, fetch):
    try:
        return fetch(url, token), None
    except github_api.GhError as e:
        return None, str(e)
    except Exception as e:
        return None, str(e)


def _paginate(url, token, fetch, max_pages=5):
    """按 page=N 翻页聚合列表项;某页返回 <100 或空即停。

    返回 (items, err, truncated):err 非空表示中途失败,truncated=True 表示
    跑满 max_pages 仍可能被截断(不再静默把大仓库钉在 100 封顶)。
    """
    items = []
    truncated = False
    err = None
    for page in range(1, max_pages + 1):
        sep = "&" if "?" in url else "?"
        data, e = _call(f"{url}{sep}page={page}", token, fetch)
        if e:
            err = e
            break
        if not isinstance(data, list):
            err = "unexpected paginated payload"
            break
        items.extend(data)
        if len(data) < 100:
            break
    else:
        truncated = True      # 每页都恰好 100,大概率仍有更多
    return items, err, truncated


def fetch_contributors(full_name, token, fetch=None):
    fetch = fetch or github_api.gh_get
    url = f"{API}/repos/{full_name}/contributors?per_page=100&anon=0"
    items, err, truncated = _paginate(url, token, fetch)
    if err:
        if items:
            return _ok(len(items), truncated=True, pagination_error=err)
        return _missing(err)
    return _ok(len(items), truncated=truncated)


def fetch_commits(full_name, token, now, fetch=None, days=30):
    fetch = fetch or github_api.gh_get
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"{API}/repos/{full_name}/commits?per_page=100&since={urllib.parse.quote(since)}"
    items, err, truncated = _paginate(url, token, fetch)
    latest_sha = None
    if items and isinstance(items[0], dict):
        latest_sha = items[0].get("sha")
    if err:
        if items:
            return _ok(len(items), latest_commit_sha=latest_sha,
                       truncated=True, pagination_error=err)
        return _missing(err)
    return _ok(len(items), latest_commit_sha=latest_sha, truncated=truncated)


def _parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _median(values):
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def parse_issues(items):
    """从 issue 列表计算 total/close_rate/响应(关闭)时长中位数(小时)。

    过滤 pull_request 条目;total=0 时 close_rate/response_hours 为 None(缺失)。
    """
    real = [it for it in (items or []) if isinstance(it, dict) and "pull_request" not in it]
    total = len(real)
    closed = 0
    hours = []
    for it in real:
        created = _parse_iso(it.get("created_at"))
        closed_at = _parse_iso(it.get("closed_at"))
        if it.get("state") == "closed" or closed_at is not None:
            closed += 1
        if created and closed_at and closed_at >= created:
            hours.append((closed_at - created).total_seconds() / 3600.0)
    return {
        "issues_total": total,
        "issue_close_rate": (closed / total) if total > 0 else None,
        "issue_response_hours": _median(hours),
    }


def fetch_issues(full_name, token, fetch=None):
    fetch = fetch or github_api.gh_get
    url = f"{API}/repos/{full_name}/issues?state=all&per_page=100"
    items, err, truncated = _paginate(url, token, fetch)
    if err:
        if items:
            parsed = parse_issues(items)
            return {"status": "ok", "error": None, "truncated": True,
                    "pagination_error": err, **parsed}
        return _missing(err)
    parsed = parse_issues(items)
    return {"status": "ok", "error": None, "truncated": truncated, **parsed}


def _sum_downloads(items):
    downloads = 0
    for rel in items or []:
        if not isinstance(rel, dict):
            continue
        for asset in rel.get("assets") or []:
            if isinstance(asset, dict):
                try:
                    downloads += int(asset.get("download_count") or 0)
                except (TypeError, ValueError):
                    pass
    return downloads


def fetch_releases(full_name, token, fetch=None):
    """releases 是 downloads(生产采用)的真实来源,按页聚合;被截断则标记。"""
    fetch = fetch or github_api.gh_get
    url = f"{API}/repos/{full_name}/releases?per_page=100"
    items, err, truncated = _paginate(url, token, fetch)
    downloads = _sum_downloads(items)
    if err:
        if items:
            return {"status": "ok", "error": None, "release_count": len(items),
                    "downloads": downloads, "truncated": True, "pagination_error": err}
        return _missing(err)
    return {"status": "ok", "error": None, "release_count": len(items),
            "downloads": downloads, "truncated": truncated}


def fetch_readme(full_name, token, fetch=None, max_chars=20000):
    fetch = fetch or github_api.gh_get
    url = f"{API}/repos/{full_name}/readme"
    data, err = _call(url, token, fetch)
    if err:
        return _missing(err)
    if not isinstance(data, dict) or not data.get("content"):
        return _missing("readme 内容缺失")
    try:
        raw = base64.b64decode(data["content"]).decode("utf-8", "replace")
    except Exception as e:
        return _missing(f"readme 解码失败: {e}")
    text = raw[:max_chars]
    return {"status": "ok", "error": None, "readme_chars": len(raw),
            "readme_excerpt": text[:500], "readme_encoding": data.get("encoding"),
            "readme_sha": hashlib.sha256(raw.encode("utf-8")).hexdigest()}


def deep_dive_repo(full_name, token, now, fetch=None, dependents_adapter=None):
    """对单个 repo 做 Tier2 深挖;返回统一 dict,缺失字段为 None 并列入 missing。"""
    fetch = fetch or github_api.gh_get
    adapter = dependents_adapter or adapters.NullDependentsAdapter()
    errors = {}

    contributors = fetch_contributors(full_name, token, fetch)
    commits = fetch_commits(full_name, token, now, fetch)
    issues = fetch_issues(full_name, token, fetch)
    releases = fetch_releases(full_name, token, fetch)
    readme = fetch_readme(full_name, token, fetch)
    dep = adapter.fetch(full_name)

    def _v(res, key):
        if isinstance(res, dict) and res.get("status") == "ok":
            return res.get(key)
        return None

    out = {
        "unique_contributors": _v(contributors, "value"),
        "commits_30d": _v(commits, "value"),
        "issues_total": _v(issues, "issues_total"),
        "issue_close_rate": _v(issues, "issue_close_rate"),
        "issue_response_hours": _v(issues, "issue_response_hours"),
        "release_count": _v(releases, "release_count"),
        "downloads": _v(releases, "downloads"),
        "readme_chars": _v(readme, "readme_chars"),
        "readme_excerpt": _v(readme, "readme_excerpt"),
        "readme_sha": _v(readme, "readme_sha"),
        "latest_commit_sha": (commits.get("latest_commit_sha")
                              if isinstance(commits, dict) and commits.get("status") == "ok" else None),
        "dependents": dep.get("dependents"),
        "dependents_source": dep.get("source"),
    }
    for name, res in [("contributors", contributors), ("commits", commits), ("issues", issues),
                      ("releases", releases), ("readme", readme)]:
        if isinstance(res, dict) and res.get("error"):
            errors[name] = res["error"]
    if dep.get("error"):
        errors["dependents"] = dep["error"]
    out["missing"] = [f for f in TIER2_FIELDS if out.get(f) is None]
    out["missing_cache_meta"] = [f for f in CACHE_META_FIELDS if out.get(f) is None]
    out["errors"] = errors
    # 翻页到上限仍被截断的字段(大仓库不再静默钉在 100 封顶)
    out["truncated_fields"] = [
        name for name, res in [("contributors", contributors), ("commits", commits),
                               ("issues", issues), ("releases", releases)]
        if isinstance(res, dict) and res.get("truncated")
    ]
    return out


def deep_dive_many(full_names, token, now, limit=30, fetch=None, dependents_adapter=None,
                   budget_calls=0, log=print, progress=None):
    """对前 limit 个 repo 做 Tier2;budget_calls>0 时按每次 5 个 GitHub 调用控制预算。

    progress(done, total) 可选,每处理完一个 repo 回调一次,用于上报进度。
    """
    fetch = fetch or github_api.gh_get
    adapter = dependents_adapter or adapters.get_dependents_adapter()
    names = list(full_names)[:max(int(limit), 0)]
    out = {}
    used = 0
    for i, name in enumerate(names):
        if budget_calls and used + GITHUB_CALLS_PER_REPO > budget_calls:
            log(f"Tier2 预算用尽(已用 ~{used} 次调用 / 预算 {budget_calls}),跳过剩余 {len(names) - i} 个 repo")
            break
        out[name] = deep_dive_repo(name, token, now, fetch=fetch, dependents_adapter=adapter)
        used += GITHUB_CALLS_PER_REPO
        if progress:
            progress(i + 1, len(names))
    return out
