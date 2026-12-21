"""
GitHub 趋势 Agent —— MVP 骨架(v1)
最小链路: T0 粗筛 → trend_score → gate 三态 → 每日输出(unknown 主角)

目标: 实测「真正新的项目(unknown)能不能冒头」,而不是被成熟栈淹没。

运行:
  mock(无网络,验证逻辑):  python main.py --mock
  真实(未认证,有速率限制): python main.py
  真实(带 token):          set GH_TOKEN=xxx && python main.py
"""
import os, json, time, argparse, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

# ---------------- 阈值 / 分桶(均待真实数据校准) ----------------
TOP_N = 40                 # Tier1 用 REST 拉元数据的候选数
GATE_MIN_FORKS = 5         # 采用代理:MVP 用 forks,生产改 dependents
STALE_DAYS = 30            # market_signal_table 过期阈值

LANG_BUCKETS = {
    "javascript": "JS/TS", "typescript": "JS/TS",
    "rust": "Rust", "go": "Go", "python": "Python/ML",
    "java": "JVM", "kotlin": "JVM", "scala": "JVM",
    "c": "C/C++", "cpp": "C/C++", "c++": "C/C++",
}

def lang_bucket(lang):
    return LANG_BUCKETS.get((lang or "").lower(), "其他")

def age_bucket(created_at, now):
    d = (now - created_at).days
    return "0-30d" if d <= 30 else "30-90d" if d <= 90 else "90-180d" if d <= 180 else ">=180d"

def search_queries(now):
    d90 = (now - timedelta(days=90)).strftime("%Y-%m-%d")
    d7  = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    base = f"created:>={d90} pushed:>={d7} stars:>=200 is:fork:false"
    return [base, base + " language:Rust", base + " language:TypeScript"]

# ---------------- GitHub API ----------------
def gh_get(url, token):
    h = {"Accept": "application/vnd.github+json", "User-Agent": "trend-agent-mvp"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
        return json.load(r)

def tier0_search(token, now):
    out, seen = [], set()
    for q in search_queries(now):
        url = "https://api.github.com/search/repositories?q=" + urllib.parse.quote(q) + "&sort=stars&per_page=30"
        for it in gh_get(url, token).get("items", []):
            if it["full_name"] in seen:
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
def gate(row, market):
    sig = market.get(row["lang"] or "", {})
    lv, updated = sig.get("level", "unknown"), sig.get("updated_at", "")
    if updated:
        upd = datetime.fromisoformat(updated).replace(tzinfo=timezone.utc)
        stale = (datetime.now(timezone.utc) - upd).days > STALE_DAYS
    else:
        stale = True
    lv = "unknown" if stale else lv          # 过期信号不当 pass/fail 用
    # demand(就业信号)与 adoption(forks 热度)是正交的:热度不能抬升路由。
    # 正在爆发的全新语言 forks 再高,demand 仍是 unknown——这正是要它冒头的位置。
    if lv == "declining":
        return "fail"
    if lv in ("rising", "neutral"):
        return "pass"
    return "unknown"

# ---------------- ⑧ 每日输出 ----------------
def daily(rows, market):
    for r in rows:
        r["route"] = gate(r, market)
        r["demand"] = market.get(r["lang"] or "", {}).get("level", "unknown")
        r["adopted"] = r["forks"] >= GATE_MIN_FORKS
    unk = [r for r in rows if r["route"] == "unknown"]
    pas = [r for r in rows if r["route"] == "pass"]
    fail = [r for r in rows if r["route"] == "fail"]

    def show(title, items, n):
        print(f"\n== {title} ==")
        for r in sorted(items, key=lambda x: -x["pct"])[:n]:
            print(f"  {r['full_name']:<36} {r['lang'] or '-':<12} {r['bucket'][0]:<9} {r['bucket'][1]:<8} "
                  f"pct={r['pct']:.2f} v={r['velocity']:.0f}/d forks={r['forks']}"
                  f"{'·adopted' if r['adopted'] else ''} demand={r['demand']}")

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

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true")
    args = ap.parse_args()
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    market = json.load(open(seed, encoding="utf-8"))
    now = datetime.now(timezone.utc)

    if args.mock:
        rows = trend_score(mock_rows(), now)
    else:
        token = os.environ.get("GH_TOKEN")
        cands = tier0_search(token, now)
        rows = []
        for c in cands[:TOP_N]:
            try:
                rows.append(tier1_meta(c["full_name"], token))
                time.sleep(0.5)            # 尊重 60/hr 限流
            except Exception as e:
                print("skip", c["full_name"], e)
        rows = trend_score(rows, now)

    daily(rows, market)

if __name__ == "__main__":
    main()
