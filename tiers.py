"""数据采集层(当前为 Tier0/Tier1 基础实现;后续阶段扩展 GraphQL 与 Tier2)。"""
import re
import urllib.parse
from datetime import timedelta

import github_api

EXCLUDE_RE = re.compile(r"\b(awesome|interview)\b", re.I)


def is_excluded(it):
    if it.get("fork"):
        return True
    hay = " ".join([it.get("full_name") or "", it.get("description") or "",
                    " ".join(it.get("topics") or [])])
    return bool(EXCLUDE_RE.search(hay))


def search_queries(now):
    d90 = (now - timedelta(days=90)).strftime("%Y-%m-%d")
    d7 = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    # fork 由 GitHub 搜索默认排除;awesome/interview 在客户端过滤,避免限定符语法差异导致空结果
    base = f"created:>={d90} pushed:>={d7} stars:>=200"
    return [base, base + " language:Rust", base + " language:TypeScript"]


def tier0_search(token, now, fetch=None, queries=None):
    fetch = fetch or github_api.gh_get
    out, seen = [], set()
    for q in (queries if queries is not None else search_queries(now)):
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


def tier1_meta(full_name, token, fetch=None):
    fetch = fetch or github_api.gh_get
    return fetch(f"https://api.github.com/repos/{full_name}", token)
