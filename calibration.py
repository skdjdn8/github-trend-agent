"""离线校准(v5 ⑥ → ③/⑤):基于已标注 labels 产出可选的 trend/quality 权重与 few-shot 示例。

原则:
  - v5 默认权重是显式基线并始终保留在 calibration.baseline 中:
      trend:   growth 0.45 / adoption_growth 0.45 / community 0.10
      quality: trend 0.30 / substance 0.30 / growth 0.20 / problem 0.10 / lifecycle 0.10
  - 样本不足(默认 calibration_min_samples=8,且需正向>=2、负向>=1)或无标签 → status=pending,
    保持 v5 默认权重,不产出 calibrated 权重,不允许启用。
  - 样本足够 → status=ready,产出小幅、可解释的校准权重(向正负样本区分度更高的维度偏移,
    归一化、单维下限 0.05)与 few-shot 示例;但默认 enabled=False,必须显式 --calibrate-enable 才生效。
  - 校准结果写入 profiles 表 key=calibration(权重、few-shot ids、样本数、时间、启用状态、基线)。
  - 启用后:
      * llm 强模型 prompt 使用校准 quality 权重 + 独立 few-shot 示例区;prompt/缓存 key 带校准版本,
        旧 prompt 缓存不会冒充新结果;
      * scoring.trend_score 可传校准 trend 权重(调用方在明确启用时传入);
      * 报告同时给出 baseline 与 calibrated 版本。
  - few-shot 仅来自本地已标注 labels(含明确 source=offline_fixture 的 fixture),不伪造真实反馈。
"""
import hashlib
import json
from datetime import datetime, timezone

import config
import feedback
import llm
import scoring
import storage

CALIBRATION_KEY = "calibration"
BASELINE_VERSION = "v5-baseline"
CALIBRATION_ALPHA = 0.05       # 区分度偏移系数(除以 5 归一化后),保守避免小样本过拟合
CALIBRATION_MIN_WEIGHT = 0.05  # 校准后单维权重下限
MIN_POSITIVE_SAMPLES = 2
MIN_NEGATIVE_SAMPLES = 1


def _utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical_hash(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def load_calibration(conn):
    cal = storage.get_profile(conn, CALIBRATION_KEY)
    return cal if isinstance(cal, dict) else None


def _baseline_block():
    return {
        "trend_weights": dict(scoring.DEFAULT_TREND_WEIGHTS),
        "quality_weights": dict(llm.SCORE_WEIGHTS),
        "prompt_version": llm.PROMPT_VERSION,
    }


def _source_breakdown(labels):
    out = {}
    for lb in labels:
        src = lb.get("source") or "-"
        out[src] = out.get(src, 0) + 1
    return out


def _mean_diff(pos_values, neg_values):
    """返回 {key: (pos_mean - neg_mean) / 5} 与样本计数;任一为空返回 None。"""
    if not pos_values or not neg_values:
        return None
    diffs = {}
    for k in pos_values[0]:
        pm = sum(v[k] for v in pos_values) / len(pos_values)
        nm = sum(v[k] for v in neg_values) / len(neg_values)
        diffs[k] = (pm - nm) / 5.0
    return diffs


def _adjust_weights(baseline, diffs):
    """可解释的小幅偏移:raw = base + alpha*(diff - mean_diff),clamp>=0.05,归一化。"""
    keys = list(baseline.keys())
    mean_d = sum(diffs[k] for k in keys) / len(keys)
    raw = {}
    for k in keys:
        raw[k] = max(CALIBRATION_MIN_WEIGHT,
                     baseline[k] + CALIBRATION_ALPHA * (diffs[k] - mean_d))
    total = sum(raw.values())
    weights = {k: round(raw[k] / total, 4) for k in keys}
    last = keys[-1]
    weights[last] = round(1.0 - sum(weights[k] for k in keys[:-1]), 4)
    return weights


def _latest_score_components(conn, repo_id):
    row = conn.execute(
        "SELECT growth, adoption_growth, community FROM scores "
        "WHERE repo_id = ? ORDER BY date DESC, id DESC LIMIT 1", (repo_id,)
    ).fetchone()
    if not row:
        return None
    vals = {k: row[k] for k in ("growth", "adoption_growth", "community")}
    if any(v is None for v in vals.values()):
        return None
    return vals


def _latest_strong_scores(conn, repo_id):
    row = conn.execute(
        "SELECT result_json FROM llm_judgments WHERE repo_id = ? AND stage = 'strong' "
        "AND result_json IS NOT NULL ORDER BY date DESC, id DESC LIMIT 1", (repo_id,)
    ).fetchone()
    if not row:
        return None
    try:
        result = json.loads(row["result_json"])
    except (TypeError, ValueError):
        return None
    scores = result.get("scores") if isinstance(result, dict) else None
    if not isinstance(scores, dict):
        return None
    if any(k not in scores or scores[k] is None for k in llm.SCORE_KEYS):
        return None
    return {"scores": {k: float(scores[k]) for k in llm.SCORE_KEYS},
            "verdict": result.get("verdict"), "quality_score": result.get("quality_score"),
            "reason": (result.get("reason") or "")[:160],
            "is_mock": "mock" in json.dumps(result, ensure_ascii=False).lower()}


def _build_few_shot(conn, labels, max_n):
    positives = [lb for lb in labels if lb.get("feedback") in feedback.POSITIVE_SIGNALS]
    # 最近优先、同 repo 去重
    positives.sort(key=lambda lb: (str(lb.get("date") or ""), int(lb.get("id") or 0)), reverse=True)
    examples, seen, ids = [], set(), []
    for lb in positives:
        if lb["repo_id"] in seen:
            continue
        seen.add(lb["repo_id"])
        ref = _latest_strong_scores(conn, lb["repo_id"])
        ex = {
            "label_id": lb["id"],
            "repo_id": lb["repo_id"],
            "full_name": lb["full_name"],
            "signal": lb["feedback"],
            "source": lb.get("source"),
            "date": lb.get("date"),
            "lang": lb.get("lang"),
            "reference": None,
            "reference_mock": False,
        }
        if ref:
            ex["reference"] = {
                "scores": ref["scores"],
                "quality_score": ref["quality_score"],
                "verdict": ref["verdict"],
                "reason": ref["reason"],
            }
            ex["reference_mock"] = ref["is_mock"]
        examples.append(ex)
        ids.append(lb["id"])
        if len(examples) >= max_n:
            break
    return examples, ids


def calibrate(conn, cfg=None):
    """基于已标注 labels 计算校准(样本不足 → pending 并保持基线);写入 profiles。"""
    cfg = cfg or config.AgentConfig()
    prev = load_calibration(conn) or {}
    labels = feedback.list_feedback(conn)
    total = len(labels)
    positives = [lb for lb in labels if lb.get("feedback") in feedback.POSITIVE_SIGNALS]
    negatives = [lb for lb in labels if lb.get("feedback") in feedback.NEGATIVE_SIGNALS]
    min_samples = int(cfg.calibration_min_samples)
    sufficient = (total >= min_samples and len(positives) >= MIN_POSITIVE_SAMPLES
                  and len(negatives) >= MIN_NEGATIVE_SAMPLES)
    base = _baseline_block()
    sources = _source_breakdown(labels)

    if not sufficient:
        reasons = []
        if total < min_samples:
            reasons.append(f"samples={total}<{min_samples}")
        if len(positives) < MIN_POSITIVE_SAMPLES:
            reasons.append(f"positive={len(positives)}<{MIN_POSITIVE_SAMPLES}")
        if len(negatives) < MIN_NEGATIVE_SAMPLES:
            reasons.append(f"negative={len(negatives)}<{MIN_NEGATIVE_SAMPLES}")
        cal = {
            "status": "pending",
            "version": None,
            "baseline_version": BASELINE_VERSION,
            "enabled_version": None,
            "enabled": False,
            "sample_count": total,
            "positive_count": len(positives),
            "negative_count": len(negatives),
            "min_samples": min_samples,
            "sufficient": False,
            "pending_reason": "; ".join(reasons),
            "updated_at": _utc_now_iso(),
            "baseline": base,
            "calibrated": None,
            "few_shot_ids": [],
            "few_shot": [],
            "source_breakdown": sources,
            "explain": "样本不足或无标签:保持 v5 默认权重与 pending 状态,不启用校准",
            "note": "pending 状态下 v5 基线权重生效;不伪造校准结果",
        }
        storage.set_profile(conn, CALIBRATION_KEY, cal)
        return cal

    # ---- trend 权重:有 scores 的已标注 repo ----
    pos_comp, neg_comp = [], []
    for lb in labels:
        comp = _latest_score_components(conn, lb["repo_id"])
        if comp is None:
            continue
        if lb.get("feedback") in feedback.POSITIVE_SIGNALS:
            pos_comp.append(comp)
        elif lb.get("feedback") in feedback.NEGATIVE_SIGNALS:
            neg_comp.append(comp)
    trend_diffs = _mean_diff(pos_comp, neg_comp)
    if trend_diffs is not None:
        trend_weights = _adjust_weights(dict(scoring.DEFAULT_TREND_WEIGHTS), trend_diffs)
        trend_note = f"adjusted from {len(pos_comp)} positive / {len(neg_comp)} negative scored labels"
        trend_source = "calibrated"
    else:
        trend_weights = dict(scoring.DEFAULT_TREND_WEIGHTS)
        trend_note = "scores 样本不足,保留基线 trend 权重"
        trend_source = "baseline"

    # ---- quality 权重:有强模型 rubric 分数的已标注 repo ----
    pos_q, neg_q = [], []
    for lb in labels:
        ref = _latest_strong_scores(conn, lb["repo_id"])
        if not ref:
            continue
        if lb.get("feedback") in feedback.POSITIVE_SIGNALS:
            pos_q.append(ref["scores"])
        elif lb.get("feedback") in feedback.NEGATIVE_SIGNALS:
            neg_q.append(ref["scores"])
    quality_diffs = _mean_diff(pos_q, neg_q)
    if quality_diffs is not None:
        quality_weights = _adjust_weights(dict(llm.SCORE_WEIGHTS), quality_diffs)
        quality_note = f"adjusted from {len(pos_q)} positive / {len(neg_q)} negative judged labels"
        quality_source = "calibrated"
    else:
        quality_weights = dict(llm.SCORE_WEIGHTS)
        quality_note = "strong judgment 样本不足,保留基线 quality 权重"
        quality_source = "baseline"

    few_shot, few_shot_ids = _build_few_shot(conn, labels, int(cfg.calibration_fewshot_max))
    version_src = {
        "trend_weights": trend_weights,
        "quality_weights": quality_weights,
        "few_shot_ids": few_shot_ids,
        "few_shot": [{k: ex[k] for k in ("label_id", "full_name", "signal", "source", "date")}
                     for ex in few_shot],
    }
    version = "cal-" + _canonical_hash(version_src)
    enabled_version = prev.get("enabled_version") if prev.get("enabled_version") == version else None
    cal = {
        "status": "ready",
        "version": version,
        "baseline_version": BASELINE_VERSION,
        "enabled_version": enabled_version,
        "enabled": enabled_version == version,
        "sample_count": total,
        "positive_count": len(positives),
        "negative_count": len(negatives),
        "min_samples": min_samples,
        "sufficient": True,
        "pending_reason": None,
        "updated_at": _utc_now_iso(),
        "baseline": base,
        "calibrated": {
            "trend_weights": trend_weights,
            "quality_weights": quality_weights,
            "few_shot_ids": few_shot_ids,
            "notes": {
                "trend": trend_note, "trend_source": trend_source,
                "quality": quality_note, "quality_source": quality_source,
                "alpha": CALIBRATION_ALPHA, "min_weight": CALIBRATION_MIN_WEIGHT,
            },
        },
        "few_shot_ids": few_shot_ids,
        "few_shot": few_shot,
        "source_breakdown": sources,
        "explain": ("校准权重=基线 + 0.05*(维度区分度-均值),单维下限 0.05 后归一化;"
                    "few-shot 仅取已标注正向样本(含 source 标记)"),
        "note": ("校准基于本地已标注 labels;少量样本可能过拟合,默认不启用;"
                 "需显式 --calibrate-enable 才生效,报告同时给出基线/校准版本"),
    }
    storage.set_profile(conn, CALIBRATION_KEY, cal)
    return cal


def enable(conn):
    """显式启用当前 ready 校准版本;pending/无校准不允许启用。"""
    cal = load_calibration(conn)
    if not cal or cal.get("status") != "ready" or not cal.get("version"):
        raise ValueError("校准未就绪(pending 或无校准结果),无法启用;保持 v5 基线权重")
    cal["enabled_version"] = cal["version"]
    cal["enabled"] = True
    cal["updated_at"] = _utc_now_iso()
    storage.set_profile(conn, CALIBRATION_KEY, cal)
    return cal


def disable(conn):
    """回退到 v5 基线(保留已产出的校准结果,仅取消启用)。"""
    cal = load_calibration(conn)
    if not cal:
        return None
    cal["enabled_version"] = None
    cal["enabled"] = False
    cal["updated_at"] = _utc_now_iso()
    storage.set_profile(conn, CALIBRATION_KEY, cal)
    return cal


def active_settings(conn):
    """当前生效设置:仅在 ready 且 enabled_version==version 时用校准版,否则基线。"""
    cal = load_calibration(conn) or {}
    base = _baseline_block()
    ready = cal.get("status") == "ready" and bool(cal.get("version"))
    enabled = bool(ready and cal.get("enabled_version") == cal.get("version"))
    if enabled:
        calibrated = cal.get("calibrated") or {}
        quality_weights = calibrated.get("quality_weights") or base["quality_weights"]
        trend_weights = calibrated.get("trend_weights") or base["trend_weights"]
        settings = {
            "enabled": True,
            "ready": True,
            "status": "ready",
            "version": cal["version"],
            "baseline_version": BASELINE_VERSION,
            "prompt_version": llm.effective_prompt_version({
                "enabled": True, "version": cal["version"]}),
            "quality_weights": quality_weights,
            "trend_weights": trend_weights,
            "few_shot": cal.get("few_shot") or [],
            "few_shot_ids": cal.get("few_shot_ids") or [],
        }
    else:
        settings = {
            "enabled": False,
            "ready": ready,
            "status": cal.get("status") or "none",
            "version": BASELINE_VERSION,
            "baseline_version": BASELINE_VERSION,
            "prompt_version": llm.PROMPT_VERSION,
            "quality_weights": dict(base["quality_weights"]),
            "trend_weights": dict(base["trend_weights"]),
            "few_shot": [],
            "few_shot_ids": [],
        }
    settings["baseline_quality_weights"] = dict(base["quality_weights"])
    settings["baseline_trend_weights"] = dict(base["trend_weights"])
    settings["calibration_version"] = cal.get("version") if enabled else None
    return settings


def format_summary(cal, settings=None):
    lines = []
    if not cal:
        lines.append("校准: (无校准记录; 保持 v5 基线权重, 状态 pending)")
        lines.append(f"  baseline trend_weights={json.dumps(scoring.DEFAULT_TREND_WEIGHTS, ensure_ascii=False)}")
        lines.append(f"  baseline quality_weights={json.dumps(llm.SCORE_WEIGHTS, ensure_ascii=False)}")
        return "\n".join(lines)
    lines.append(
        f"校准({cal.get('status')}): samples={cal.get('sample_count')}/{cal.get('min_samples')} "
        f"positive={cal.get('positive_count')} negative={cal.get('negative_count')} "
        f"enabled={cal.get('enabled')} version={cal.get('version')} "
        f"baseline_version={cal.get('baseline_version')}")
    if cal.get("pending_reason"):
        lines.append(f"  pending_reason: {cal['pending_reason']}")
    base = cal.get("baseline") or _baseline_block()
    lines.append(f"  baseline: trend_weights={json.dumps(base.get('trend_weights'), ensure_ascii=False)} "
                 f"quality_weights={json.dumps(base.get('quality_weights'), ensure_ascii=False)} "
                 f"prompt_version={base.get('prompt_version')}")
    calibrated = cal.get("calibrated")
    if calibrated:
        lines.append(f"  calibrated: trend_weights={json.dumps(calibrated.get('trend_weights'), ensure_ascii=False)} "
                     f"quality_weights={json.dumps(calibrated.get('quality_weights'), ensure_ascii=False)}")
        lines.append(f"  few_shot_ids={cal.get('few_shot_ids')} "
                     f"few_shot={[ex.get('full_name') for ex in cal.get('few_shot') or []]}")
        lines.append(f"  notes: {json.dumps(calibrated.get('notes'), ensure_ascii=False)}")
    else:
        lines.append("  calibrated: None(样本不足,保持 v5 基线)")
    if settings:
        lines.append(f"  active_version={settings.get('version')} enabled={settings.get('enabled')} "
                     f"prompt_version={settings.get('prompt_version')}")
    if cal.get("source_breakdown"):
        lines.append(f"  sources={json.dumps(cal['source_breakdown'], ensure_ascii=False)}")
    lines.append(f"  note: {cal.get('note')}")
    return "\n".join(lines)
