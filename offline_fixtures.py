"""离线端到端 fixture:T0/Tier1/Tier2/历史快照,全部相对 now 生成,不联网。"""
import hashlib
from datetime import timedelta

import tier2


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _t2(dependents=None, downloads=None, contributors=None, close_rate=None,
        response_hours=None, releases=None, readme_chars=None, dependents_source=None, **extra):
    d = {
        "unique_contributors": contributors,
        "commits_30d": extra.get("commits_30d"),
        "issues_total": extra.get("issues_total"),
        "issue_close_rate": close_rate,
        "issue_response_hours": response_hours,
        "release_count": releases,
        "downloads": downloads,
        "readme_chars": readme_chars,
        "readme_excerpt": ("# README fixture\n" + "x" * 40) if readme_chars else None,
        "dependents": dependents,
        "dependents_source": dependents_source or ("fixture" if dependents is not None else "unavailable"),
        "errors": {},
    }
    d["missing"] = [f for f in tier2.TIER2_FIELDS if d.get(f) is None]
    return d


def _search_item(full_name, lang, stars, age_days, now, desc="", topics=None, fork=False, forks=None):
    return {
        "full_name": full_name,
        "language": lang,
        "stargazers_count": stars,
        "forks_count": forks if forks is not None else max(stars // 200, 1),
        "created_at": _iso(now - timedelta(days=age_days)),
        "description": desc,
        "topics": topics or [],
        "fork": fork,
    }


def _tier1(item, github_id):
    return {
        "id": github_id,
        "full_name": item["full_name"],
        "description": item["description"],
        "html_url": "https://github.com/" + item["full_name"],
        "created_at": item["created_at"],
        "pushed_at": item["created_at"],          # 仅展示字段
        "stargazers_count": item["stargazers_count"],
        "forks_count": item["forks_count"],
        "fork": item["fork"],
        "language": item["language"],
        "topics": item["topics"],
        "license": "MIT",
        "_source": "offline_fixture",
    }


def build(now):
    # (name, lang, stars, age_days, desc, topics)
    specs = [
        ("new/rust-tool", "Rust", 900, 11, "fast rust cli tool", ["cli", "rust"]),
        ("rust/fast-parser", "Rust", 400, 20, "zero-copy parser", ["parser"]),
        ("new/zig-crypto", "Zig", 1200, 20, "crypto toolkit in zig", ["crypto"]),
        ("new/ts-bundler", "TypeScript", 600, 31, "typescript bundler", ["bundler"]),
        ("web/ts-ui", "TypeScript", 350, 15, "ui components", ["ui"]),
        ("go/agent-kit", "Go", 3000, 40, "agent framework in go", ["agent"]),
        ("go/cli-tool", "Go", 450, 20, "go cli helper", ["cli"]),
        ("ml/py-agent", "Python", 800, 25, "python agent library", ["llm"]),
        ("ml/py-lib", "Python", 500, 40, "python ml utilities", ["ml"]),
        ("jvm/spring-like", "Java", 1500, 45, "jvm service framework", ["jvm"]),
        ("jvm/kotlin-svc", "Kotlin", 420, 10, "kotlin service kit", ["kotlin"]),
        ("sys/cpp-db", "C++", 700, 60, "embedded c++ database", ["database"]),
        ("sys/cpp-net", "C++", 300, 15, "c++ networking", ["network"]),
        ("legacy/php-cms", "PHP", 900, 50, "php cms with production users", ["cms"]),
        ("legacy/php-blog", "PHP", 260, 70, "php blog engine", ["blog"]),
    ]
    valid_items = [_search_item(n, l, s, a, now, desc=d, topics=t) for n, l, s, a, d, t in specs]
    # 干扰样本:awesome 列表、fork、重复项 —— 应被 T0 过滤/去重
    excluded = [
        _search_item("a/awesome-rust", "Rust", 5000, 20, now, desc="awesome list of rust", topics=["awesome"]),
        _search_item("b/forked-tool", "Go", 9999, 10, now, desc="forked tool", fork=True),
        dict(valid_items[0]),                         # 重复 new/rust-tool
    ]
    t0_items = valid_items + excluded
    tier1_by_name = {it["full_name"]: _tier1(it, i + 1000) for i, it in enumerate(valid_items)}

    tier2_by_name = {
        "new/rust-tool": _t2(30, 1500, 12, 0.6, 18, 2, 5000, commits_30d=45, issues_total=20),
        "rust/fast-parser": _t2(15, 400, 8, 0.5, 30, 1, 3200, commits_30d=30, issues_total=10),
        "new/zig-crypto": _t2(None, 0, 5, 0.33, 48, 0, 2000, commits_30d=25, issues_total=3),
        "new/ts-bundler": _t2(12, 800, 6, 0.8, 12, 1, 2800, commits_30d=20, issues_total=5),
        "web/ts-ui": _t2(),                           # 数据源全缺失(演示缺失不伪造 0)
        "go/agent-kit": _t2(40, 2000, 20, 0.7, 20, 3, 6000, commits_30d=60, issues_total=30),
        "go/cli-tool": _t2(8, 200, 4, 0.75, 8, 1, 1500, commits_30d=15, issues_total=4),
        "ml/py-agent": _t2(18, 1200, 9, 0.6, 24, 2, 4200, commits_30d=35, issues_total=15),
        "ml/py-lib": _t2(None, None, 3, 0.5, 36, None, 900, commits_30d=10, issues_total=6),
        "jvm/spring-like": _t2(60, 5000, 30, 0.65, 30, 4, 8000, commits_30d=80, issues_total=40),
        "jvm/kotlin-svc": _t2(9, 300, 5, 0.7, 10, 1, 1800, commits_30d=18, issues_total=8),
        "sys/cpp-db": _t2(20, 900, 14, 0.55, 40, 2, 3500, commits_30d=50, issues_total=22),
        "sys/cpp-net": _t2(None, 150, 3, 0.5, 15, 1, 1100, commits_30d=12, issues_total=4),
        "legacy/php-cms": _t2(25, 5000, 15, 0.6, 25, 3, 4500, commits_30d=40, issues_total=18),
        "legacy/php-blog": _t2(0, 50, 2, 0.4, 60, 0, 600, commits_30d=8, issues_total=5),
    }
    # LLM 缓存 key 所需元数据(README SHA / 最新 commit SHA):fixture 确定性生成
    for name, d in tier2_by_name.items():
        d["readme_sha"] = (hashlib.sha256((name + ":readme").encode()).hexdigest()
                           if d.get("readme_chars") is not None else None)
        d["latest_commit_sha"] = hashlib.sha256((name + ":commit").encode()).hexdigest()[:40]
        d["missing_cache_meta"] = [f for f in ("readme_sha", "latest_commit_sha") if d.get(f) is None]

    # 历史快照(30/7/3 天前):部分 repo 有真历史,其余走冷启动代理
    history = {
        "new/rust-tool": {
            30: {"stars": 300, "dependents": 10, "downloads": 500},
            7: {"stars": 380},
            3: {"stars": 420},                    # pulse=(900-420)/(900-300)=0.8 → ×0.5
        },
        "rust/fast-parser": {
            30: {"stars": 200, "dependents": 10, "downloads": 200},
            7: {"stars": 280},
            3: {"stars": 300},                    # pulse=0.5 → 不惩罚(边界)
        },
        "new/ts-bundler": {
            30: {"stars": 300, "dependents": 8, "downloads": 400},
            7: {"stars": 450},
            3: {"stars": 500},
        },
        "go/agent-kit": {
            30: {"stars": 1800, "dependents": 25, "downloads": 1000},
            7: {"stars": 2600},
            3: {"stars": 2800},
        },
        "jvm/spring-like": {
            30: {"stars": 900, "dependents": 50, "downloads": 3000},
            7: {"stars": 1300},
            3: {"stars": 1400},
        },
        "sys/cpp-db": {
            30: {"stars": 400, "dependents": 15, "downloads": 500},
            7: {"stars": 600},
            3: {"stars": 650},
        },
        "legacy/php-cms": {
            30: {"stars": 600, "dependents": 20, "downloads": 3000},
            7: {"stars": 800},
            3: {"stars": 850},
        },
        "legacy/php-blog": {
            30: {"stars": 200, "dependents": 0, "downloads": 50},
            7: {"stars": 240},
            3: {"stars": 250},
        },
    }
    return {
        "t0_items": t0_items,
        "tier1_by_name": tier1_by_name,
        "tier2_by_name": tier2_by_name,
        "history": history,
    }


def feedback_items(date0, date_prev=None):
    """M3 离线闭环 fixture 反馈:全部显式标记 source=offline_fixture(非真实用户反馈)。

    覆盖:正向(up/star)晋升门槛、负向(down)淘汰、行为统计/语言偏好、校准样本(few-shot)。
    """
    date_prev = date_prev or date0
    src = "offline_fixture"
    return [
        # 正向:go/agent-kit / ml/py-agent / sys/cpp-db 各 2 次 → 达到默认晋升门槛 2
        {"full_name": "go/agent-kit", "signal": "up", "date": date0, "dwell_ms": 4200, "source": src},
        {"full_name": "go/agent-kit", "signal": "star", "date": date0, "dwell_ms": 1500, "source": src},
        {"full_name": "ml/py-agent", "signal": "up", "date": date0, "dwell_ms": 3100, "source": src},
        {"full_name": "ml/py-agent", "signal": "star", "date": date0, "dwell_ms": 900, "source": src},
        {"full_name": "sys/cpp-db", "signal": "up", "date": date0, "dwell_ms": 2600, "source": src},
        {"full_name": "sys/cpp-db", "signal": "star", "date": date0, "dwell_ms": 1200, "source": src},
        # 单次正向:不足以晋升,但进入行为统计/偏好
        {"full_name": "new/rust-tool", "signal": "up", "date": date0, "dwell_ms": 1800, "source": src},
        {"full_name": "new/ts-bundler", "signal": "star", "date": date0, "dwell_ms": 700, "source": src},
        {"full_name": "jvm/spring-like", "signal": "up", "date": date_prev, "dwell_ms": 2200, "source": src},
        # 负向:legacy/php-cms(已在 fixture 关注池)2 次 down → 淘汰并下调探索预算
        {"full_name": "legacy/php-cms", "signal": "down", "date": date_prev, "dwell_ms": 300, "source": src},
        {"full_name": "legacy/php-cms", "signal": "down", "date": date0, "dwell_ms": 250, "source": src},
        {"full_name": "legacy/php-blog", "signal": "down", "date": date0, "dwell_ms": 400, "source": src},
        {"full_name": "new/zig-crypto", "signal": "down", "date": date0, "dwell_ms": 350, "source": src},
    ]
