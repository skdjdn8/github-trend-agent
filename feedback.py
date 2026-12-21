"""用户反馈/标签采集(v5 ⑥):up / down / star + dwell_ms + source + date。

- 复用现有 labels 表(repo_id/date/feedback/dwell_ms/source/created_at),feedback 列存信号。
- 校验:信号必须是 up|down|star;日期 YYYY-MM-DD;dwell_ms 非负整数;source 非空。
- 去重策略:同 (repo_id, date, signal, source) 视为同一条反馈,重复写入/重复导入幂等跳过
  (保留首次 dwell_ms);不同信号/不同来源仍分别记录,便于审计。
- source 如实记录(manual / offline_fixture 等),绝不把 fixture 改写成真实用户反馈。
- 批量导入 JSON(数组或 {"items":[...]} / {"labels":[...]})或 CSV(full_name,signal,date,dwell_ms,source)。
"""
import csv
import json
import os
from datetime import datetime, timezone

import storage

VALID_SIGNALS = ("up", "down", "star")
POSITIVE_SIGNALS = ("up", "star")
NEGATIVE_SIGNALS = ("down",)


class FeedbackError(ValueError):
    """反馈输入校验错误。"""


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def validate_signal(signal):
    s = str(signal or "").strip().lower()
    if s not in VALID_SIGNALS:
        raise FeedbackError(f"非法信号: {signal!r}(允许 {'|'.join(VALID_SIGNALS)})")
    return s


def validate_date(value):
    if value is None or value == "":
        return _today()
    s = str(value).strip()
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise FeedbackError(f"日期需要 YYYY-MM-DD,得到 {value!r}")
    return s


def validate_dwell_ms(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise FeedbackError(f"dwell_ms 需要非负整数,得到 {value!r}")
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise FeedbackError(f"dwell_ms 需要非负整数,得到 {value!r}")
    if v < 0:
        raise FeedbackError(f"dwell_ms 不能为负: {value!r}")
    return v


def validate_source(value):
    s = str(value or "").strip()
    if not s:
        raise FeedbackError("source 不能为空(必须如实记录来源,如 manual/offline_fixture)")
    return s


def _ensure_repo(conn, full_name):
    if not full_name or not str(full_name).strip():
        raise FeedbackError("反馈需要 full_name")
    full_name = str(full_name).strip()
    repo = storage.get_repo(conn, full_name)
    if repo:
        return repo["id"]
    return storage.upsert_repo(conn, {"full_name": full_name})


def _find_existing(conn, repo_id, date, signal, source):
    row = conn.execute(
        "SELECT id FROM labels WHERE repo_id = ? AND date = ? AND feedback = ? AND source = ? "
        "ORDER BY id LIMIT 1",
        (repo_id, date, signal, source),
    ).fetchone()
    return int(row["id"]) if row else None


def record(conn, full_name, signal, date=None, dwell_ms=None, source="manual", dedup=True):
    """记录单条反馈;返回 {"action":"added"|"duplicate","id",...}。重复键幂等跳过。"""
    signal = validate_signal(signal)
    date = validate_date(date)
    dwell_ms = validate_dwell_ms(dwell_ms)
    source = validate_source(source)
    rid = _ensure_repo(conn, full_name)
    full_name = str(full_name).strip()
    if dedup:
        existing = _find_existing(conn, rid, date, signal, source)
        if existing is not None:
            return {"action": "duplicate", "id": existing, "full_name": full_name,
                    "signal": signal, "date": date, "source": source, "dwell_ms": dwell_ms}
    label_id = storage.add_label(conn, rid, date, signal, dwell_ms=dwell_ms, source=source)
    return {"action": "added", "id": label_id, "full_name": full_name,
            "signal": signal, "date": date, "source": source, "dwell_ms": dwell_ms}


def _normalize_item(item, default_source, default_date):
    if not isinstance(item, dict):
        raise FeedbackError("每条反馈必须是 JSON 对象")
    full_name = item.get("full_name") or item.get("repo")
    if not full_name:
        raise FeedbackError("缺少 full_name")
    raw_signal = item.get("signal") if item.get("signal") is not None else item.get("feedback")
    if raw_signal is None:
        raise FeedbackError(f"{full_name}: 缺少 signal")
    signal = validate_signal(raw_signal)
    date = validate_date(item.get("date") or default_date)
    dwell_ms = validate_dwell_ms(item.get("dwell_ms"))
    source = validate_source(item.get("source") or default_source)
    return {"full_name": str(full_name).strip(), "signal": signal, "date": date,
            "dwell_ms": dwell_ms, "source": source}


def import_items(conn, items, default_source="manual", default_date=None, dedup=True):
    """批量导入反馈项;逐条校验,非法项记入 errors(不写入),合法项写入(重复键跳过)。"""
    default_date = validate_date(default_date)
    default_source = validate_source(default_source)
    result = {"total": 0, "inserted": 0, "duplicates": 0, "invalid": 0,
              "errors": [], "items": []}
    for i, raw in enumerate(items or []):
        result["total"] += 1
        try:
            item = _normalize_item(raw, default_source, default_date)
            res = record(conn, item["full_name"], item["signal"], date=item["date"],
                         dwell_ms=item["dwell_ms"], source=item["source"], dedup=dedup)
        except FeedbackError as e:
            result["invalid"] += 1
            result["errors"].append({"index": i, "error": str(e)})
            continue
        if res["action"] == "added":
            result["inserted"] += 1
        else:
            result["duplicates"] += 1
        result["items"].append(res)
    return result


def load_items(path):
    """从 JSON 或 CSV 文件读取反馈项列表(只解析,不写库)。"""
    if not path or not os.path.exists(path):
        raise FeedbackError(f"反馈文件不存在: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        with open(path, encoding="utf-8") as f:
            try:
                data = json.load(f)
            except ValueError as e:
                raise FeedbackError(f"反馈 JSON 解析失败: {e}")
        if isinstance(data, dict):
            for key in ("items", "labels", "feedback"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                data = [data]
        if not isinstance(data, list):
            raise FeedbackError("反馈 JSON 必须是数组或 {\"items\": [...]} / {\"labels\": [...]}")
        return data
    if ext == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise FeedbackError("反馈 CSV 缺少表头")
            items = []
            for row in reader:
                item = {k.strip(): (v.strip() if isinstance(v, str) else v)
                        for k, v in row.items() if k is not None}
                items.append(item)
            return items
    raise FeedbackError(f"不支持的反馈文件类型: {ext}(仅支持 .json / .csv)")


def import_file(conn, path, default_source="manual", default_date=None, dedup=True):
    items = load_items(path)
    return import_items(conn, items, default_source=default_source,
                        default_date=default_date, dedup=dedup)


def list_feedback(conn, date=None, source=None, repo_id=None):
    """查询 labels(含 full_name/lang);用于人工核对。"""
    sql = ("SELECT l.*, r.full_name, r.lang FROM labels l JOIN repos r ON r.id = l.repo_id")
    where, params = [], []
    if repo_id is not None:
        where.append("l.repo_id = ?")
        params.append(repo_id)
    if date is not None:
        where.append("l.date = ?")
        params.append(validate_date(date))
    if source is not None:
        where.append("l.source = ?")
        params.append(source)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY l.date, l.id"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def summarize(conn, date=None):
    rows = list_feedback(conn, date=date)
    counts = {"up": 0, "down": 0, "star": 0}
    sources = {}
    for r in rows:
        sig = r.get("feedback")
        if sig in counts:
            counts[sig] += 1
        src = r.get("source") or "-"
        sources[src] = sources.get(src, 0) + 1
    return {"total": len(rows), "signals": counts, "sources": sources,
            "positive": counts["up"] + counts["star"], "negative": counts["down"]}
