"""--review 交互式人工复核:列当日候选 → 输入 up/down/star/skip → 写 labels(source=manual_review)。"""
import sys

import daily_report
import feedback

SIGNALS = ("up", "down", "star")


def load_candidates(conn, date, top_n=10):
    rows = daily_report.load_rows_for_date(conn, date)
    rows = sorted(rows, key=lambda r: (r.get("trend_score") or 0.0), reverse=True)
    return rows[:max(int(top_n), 0)]


def _fmt(i, total, row):
    lang = row.get("lang") or "-"
    gate = row.get("gate_result") or row.get("route") or "-"
    score = row.get("trend_score")
    score_txt = f"{score:.3f}" if isinstance(score, (int, float)) else "-"
    return f"[{i}/{total}] {row.get('full_name')}  lang={lang} gate={gate} trend={score_txt}"


def run_review(conn, date, cfg=None, top_n=10, input_fn=None, output_fn=None):
    input_fn = input_fn or sys.stdin.readline
    output_fn = output_fn or (lambda s: print(s))
    candidates = load_candidates(conn, date, top_n=top_n)
    if not candidates:
        output_fn(f"当日({date})没有可复核候选(先跑真实扫描或 --offline 落库)。")
        return {"total": 0, "added": 0, "duplicates": 0, "signals": {}}

    output_fn(f"人工复核 {date}:共 {len(candidates)} 个候选;up=👍 down=👎 star=⭐ s=跳过 q=退出")
    counts = {"total": len(candidates), "added": 0, "duplicates": 0, "signals": {}}
    for i, row in enumerate(candidates, 1):
        output_fn(_fmt(i, len(candidates), row))
        while True:
            line = input_fn()
            if not line:  # EOF
                output_fn("(输入结束,停止复核)")
                return counts
            token = line.strip().lower()
            if token in SIGNALS:
                res = feedback.record(conn, row["full_name"], token, date=date,
                                      source="manual_review")
                counts["signals"][token] = counts["signals"].get(token, 0) + 1
                if res.get("action") == "duplicate":
                    counts["duplicates"] += 1
                else:
                    counts["added"] += 1
                output_fn(f"  已记录 {token} ({res.get('action')})")
                break
            if token in ("s", "skip", ""):
                output_fn("  跳过")
                break
            if token in ("q", "quit", "exit"):
                output_fn("退出复核")
                return counts
            output_fn("  输入无效:up/down/star/s/q")
    return counts
