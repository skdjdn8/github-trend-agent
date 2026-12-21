"""
GitHub 趋势 Agent —— MVP 骨架(v2)
最小链路: T0 粗筛 → trend_score → gate 三态 → 每日输出(unknown 主角)

目标: 实测「真正新的项目(unknown)能不能冒头」,而不是被成熟栈淹没。

运行:
  mock(无网络,验证逻辑):  python main.py --mock
  真实(未认证,有速率限制): python main.py [--top-n 20]
  真实(带 token):          set GH_TOKEN=xxx && python main.py
"""
import os, re, sys, json, time, argparse, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

# ---------------- 阈值 / 分桶(均待真实数据校准) ----------------
TOP_N = 40                 # Tier1 用 REST 拉元数据的候选数(可用 --top-n 覆盖)
FORKS_DISPLAY_MIN = 5      # 仅展示标记:forks 是热度,不是生产采用,不参与 gate
STALE_DAYS = 30            # market_signal_table 过期阈值
MAX_RETRIES = 2            # 5xx / 网络错误重试次数
RETRY_BACKOFF = 1.0        # 重试退避基数(秒)

LANG_BUCKETS = {
    "javascript": "JS/TS", "typescript": "JS/TS",
    "rust": "Rust", "go": "Go", "python": "Python/ML",
    "java": "JVM", "kotlin": "JVM", "scala": "JVM",
    "c": "C/C++/系统", "cpp": "C/C++/系统", "c++": "C/C++/系统",
}

def lang_bucket(lang):
    return LANG_BUCKETS.get((lang or "").lower(), "其他")

def age_bucket(created_at, now):
    d = (now - created_at).days
    return "0-30d" if d <= 30 else "30-90d" if d <= 90 else "90-180d" if d <= 180 else ">=180d"

def search_queries(now):
    d90 = (now - timedelta(days=90)).strftime("%Y-%m-%d")
    d7  = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    # fork 由 GitHub 搜索默认排除;awesome/interview 在客户端过滤,避免限定符语法差异导致空结果
    base = f"created:>={d90} pushed:>={d7} stars:>=200"
    return [base, base + " language:Rust", base + " language:TypeScript"]

EXCLUDE_RE = re.compile(r"\b(awesome|interview)\b", re.I)

def is_excluded(it):
    if it.get("fork"):
        return True
    hay = " ".join([it.get("full_name") or "", it.get("description") or "",
                    " ".join(it.get("topics") or [])])
    return bool(EXCLUDE_RE.search(hay))

# ---------------- GitHub API ----------------
class GhError(Exception):
    """带限流/状态信息的 GitHub 请求错误。"""
    def __init__(self, message, status=None, remaining=None, reset=None, retry_after=None, body=""):
        super().__init__(message)
        self.status = status
        self.remaining = remaining
        self.reset = reset
        self.retry_after = retry_after
        self.body = body

def gh_get(url, token, retries=MAX_RETRIES, sleep=time.sleep):
    h = {"Accept": "application/vnd.github+json", "User-Agent": "trend-agent-mvp"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            hdrs = e.headers or {}
            rem = hdrs.get("X-RateLimit-Remaining")
            reset = hdrs.get("X-RateLimit-Reset")
            retry_after = hdrs.get("Retry-After")
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            rate_limited = e.code in (403, 429) and (
                rem == "0" or retry_after is not None or "rate limit" in body.lower()
            )
            if rate_limited:
                reset_txt = ""
                if reset and str(reset).isdigit():
                    reset_txt = datetime.fromtimestamp(int(reset), timezone.utc).isoformat()
                msg = (f"GitHub 限流 HTTP {e.code} {e.reason}: remaining={rem} "
                       f"reset={reset_txt or reset or '-'} retry_after={retry_after or '-'} url={url}")
                raise GhError(msg, status=e.code, remaining=rem, reset=reset,
                              retry_after=retry_after, body=body)
            if 500 <= e.code < 600 and attempt < retries:
                last_err = GhError(f"HTTP {e.code} {e.reason}: url={url}", status=e.code, body=body)
                sleep(RETRY_BACKOFF * (2 ** attempt))
                continue
            raise GhError(f"GitHub 请求失败 HTTP {e.code} {e.reason}: url={url} body={body[:120]}",
                          status=e.code, remaining=rem, reset=reset, body=body)
        except urllib.error.URLError as e:
            if attempt < retries:
                last_err = GhError(f"网络错误 {e.reason}: url={url}")
                sleep(RETRY_BACKOFF * (2 ** attempt))
                continue
            raise GhError(f"网络错误 {e.reason}: url={url}")
    raise last_err or GhError(f"请求失败: url={url}")

def gh_rate_limit(token):
    """GET /rate_limit 不消耗额度,用于真实运行前预检。"""
    return gh_get("https://api.github.com/rate_limit", token).get("resources", {})

def tier0_search(token, now):
    out, seen = [], set()
    for q in search_queries(now):
        url = "https://api.github.com/search/repositories?q=" + urllib.parse.quote(q) + "&sort=stars&per_page=30"
        data = gh_get(url, token)
        items = data.get("items", [])
        print(f"T0 查询: total_count={data.get('total_count')} got={len(items)} q={q}")
        for it in items:
            if is_excluded(it) or it["full_name"] in seen:
                continue
            seen.add(it["full_name"])
            out.append(it)
    return out

def tier1_meta(full_name, token):
    return gh_get(f"https://api.github.com/repos/{full_name}", token)

# ---------------- ③ trend_score ----------------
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

# ---------------- ④ gate(打标 + 路由,不枪毙) ----------------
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

def gate(row, market, now=None):
    lv = effective_demand(row.get("lang"), market, now)
    # demand(就业信号)与 adoption(forks 热度)是正交的:热度不能抬升路由。
    # 正在爆发的全新语言 forks 再高,demand 仍是 unknown——这正是要它冒头的位置。
    # v5 的「生产采用(dependents/downloads)≥ 门槛」分支尚无数据源,暂不实现。
    if lv == "declining":
        return "fail"
    if lv in ("rising", "neutral"):
        return "pass"
    return "unknown"

# ---------------- ⑧ 每日输出 ----------------
def daily(rows, market, now=None):
    now = now or datetime.now(timezone.utc)
    for r in rows:
        r["route"] = gate(r, market, now)
        r["demand"] = effective_demand(r.get("lang"), market, now)
        r["fork_heavy"] = r["forks"] >= FORKS_DISPLAY_MIN
    unk = [r for r in rows if r["route"] == "unknown"]
    pas = [r for r in rows if r["route"] == "pass"]
    fail = [r for r in rows if r["route"] == "fail"]

    def show(title, items, n):
        print(f"\n== {title} ==")
        for r in sorted(items, key=lambda x: -x["pct"])[:n]:
            print(f"  {r['full_name']:<36} {r['lang'] or '-':<12} {r['bucket'][0]:<9} {r['bucket'][1]:<8} "
                  f"pct={r['pct']:.2f} v={r['velocity']:.0f}/d forks={r['forks']}"
                  f"{'·forks>=5' if r['fork_heavy'] else ''} demand={r['demand']}")

    show("新面孔(unknown · 尚无就业数据,仅趋势信号)【主角】", unk, 5)
    show("熟悉项(pass · 有就业信号)【配角】", pas, 3)
    show("探索池(fail · 非就业向,交飞轮)", fail, 3)
    print(f"\n统计: unknown={len(unk)} pass={len(pas)} fail={len(fail)}")
    print("结论: " + ("unknown 冒头 ✓" if unk else "unknown 为空 ✗ → gate/阈值/锚定源需校准"))

def mock_rows():
    return [
        {"full_name": "new/rust-tool",  "language": "Rust",       "created_at": "2026-12-10T00:00:00Z", "stargazers_count": 900,    "forks_count": 3},
        {"full_name": "new/zig-crypto", "language": "Zig",        "created_at": "2026-12-01T00:00:00Z", "stargazers_count": 1200,   "forks_count": 1},
        {"full_name": "new/ts-bundler", "language": "TypeScript", "created_at": "2026-11-20T00:00:00Z", "stargazers_count": 600,    "forks_count": 2},
        {"full_name": "mature/golang-lib", "language": "Go",      "created_at": "2024-01-01T00:00:00Z", "stargazers_count": 120000, "forks_count": 8000},
        {"full_name": "fun/php-blog",   "language": "PHP",        "created_at": "2026-10-01T00:00:00Z", "stargazers_count": 5000,   "forks_count": 3},
    ]

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--top-n", type=int, default=TOP_N, help="Tier1 拉取元数据的候选数上限(默认 %(default)s)")
    args = ap.parse_args(argv)
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    with open(seed, encoding="utf-8") as f:
        market = json.load(f)
    now = datetime.now(timezone.utc)

    if args.mock:
        rows = trend_score(mock_rows(), now)
        daily(rows, market, now)
        return 0

    token = os.environ.get("GH_TOKEN")
    try:
        res = gh_rate_limit(token)
        core = res.get("core", {})
        search = res.get("search", {})
        print(f"限流预检: search remaining={search.get('remaining')}/{search.get('limit')} "
              f"reset={search.get('reset')} | core remaining={core.get('remaining')}/{core.get('limit')} "
              f"reset={core.get('reset')} | auth={'token' if token else 'anonymous'}")
    except GhError as e:
        print(f"限流预检失败(继续尝试): {e}", file=sys.stderr)
    try:
        cands = tier0_search(token, now)
    except GhError as e:
        print(f"T0 粗筛失败: {e}", file=sys.stderr)
        return 2
    top_n = max(args.top_n, 0)
    print(f"T0 候选: {len(cands)} 个,取前 {top_n} 个拉取元数据")
    rows = []
    for c in cands[:top_n]:
        try:
            rows.append(tier1_meta(c["full_name"], token))
            time.sleep(0.5)            # 尊重 60/hr 限流
        except GhError as e:
            print(f"skip {c['full_name']}: {e}", file=sys.stderr)
            if e.status in (403, 429) and e.remaining == "0":
                print("检测到 core 限流,中止 Tier1 剩余请求", file=sys.stderr)
                break
        except Exception as e:
            print(f"skip {c['full_name']}: {e}", file=sys.stderr)
    rows = trend_score(rows, now)
    daily(rows, market, now)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
