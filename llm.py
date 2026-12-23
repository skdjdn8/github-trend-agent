"""LLM 两级评判(v5 ⑤):便宜模型 verdict → 强模型 rubric。

流程与边界:
  - 只对 gate=pass 的项目执行;unknown(新面孔主角)不做需求信号重判;fail 进探索池。
  - 便宜模型只决定「是否值得进入强模型 rubric」:
      * strong_yes / weak_yes → 进入强模型
      * no → 跳过强模型(记录 skipped_cheap_no)
      * 便宜模型调用失败/校验失败 → 保守直通强模型(记录 cheap_status=error,不静默编造)
  - 强模型使用架构文档附录 A 完整 prompt,强制 temperature=0,严格 JSON;
    校验 scores(5 维各 0-5)、verdict 枚举、quality_score 加权公式;校验失败重试并记录错误。
  - 缓存 key 至少包含:README SHA + 最新 commit SHA + release 数 + prompt 版本
    (另含 full_name/stage/model,避免跨项目/跨阶段/跨模型串用);相同 key 复用上次强模型结果。
  - Provider 可插拔:OpenAI-compatible Chat Completions(只从环境变量/配置读取 key/base/model)
    与确定性 mock provider(仅离线链路/测试,明确标记 mock,不冒充真实 LLM)。
  - 无 key/未配置时 llm_status=unavailable,不伪造 verdict 或分数。

纯标准库,零第三方依赖。
"""
import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

import storage

PROMPT_VERSION = "v5-rubric-2"
CHEAP_PROMPT_VERSION = "v5-cheap-2"
STRONG_VERDICTS = ("strong_yes", "weak_yes", "no")
SCORE_KEYS = ("problem", "trend", "substance", "growth", "lifecycle")
SCORE_WEIGHT_ORDER = ("trend", "substance", "growth", "problem", "lifecycle")
SCORE_WEIGHTS = {
    "trend": 0.30,
    "substance": 0.30,
    "growth": 0.20,
    "problem": 0.10,
    "lifecycle": 0.10,
}
BASELINE_PROMPT_VERSION = "v5-rubric-2"
QUALITY_TOLERANCE = 0.05
EVIDENCE_LEVELS = ("SELF", "DATA")
MAX_README_EXCERPT = 4000

ENV_API_KEY = "LLM_API_KEY"
ENV_API_BASE = "LLM_API_BASE"
ENV_CHEAP_MODEL = "LLM_CHEAP_MODEL"
ENV_STRONG_MODEL = "LLM_STRONG_MODEL"


class LLMError(Exception):
    """Provider 调用/协议错误(不携带 API key)。"""


class LLMValidationError(LLMError):
    """LLM 输出不符合严格 JSON / rubric 约束。"""


# ---------------- 加权公式与校验 ----------------
def weighted_quality(scores, weights=None):
    """quality_score = (0.30·trend + 0.30·substance + 0.20·growth + 0.10·problem + 0.10·lifecycle) × 20。

    weights 可选(离线校准启用时传入);默认 v5 基线 SCORE_WEIGHTS。
    """
    w = weights or SCORE_WEIGHTS
    total = sum(float(w.get(k, SCORE_WEIGHTS[k])) * float(scores[k]) for k in SCORE_KEYS)
    return round(total * 20, 6)


def format_weight_formula(weights=None):
    """公式文本:基线保持两位小数(0.30 等);校准权重按 4 位小数精确输出(避免舍入导致校验偏差)。"""
    w = weights or SCORE_WEIGHTS
    is_baseline = all(abs(float(w.get(k, SCORE_WEIGHTS[k])) - SCORE_WEIGHTS[k]) < 1e-9
                      for k in SCORE_KEYS)
    parts = []
    for k in SCORE_WEIGHT_ORDER:
        v = float(w.get(k, SCORE_WEIGHTS[k]))
        txt = f"{v:.2f}" if is_baseline else f"{v:.4f}".rstrip("0").rstrip(".")
        parts.append(f"{txt}·{k}")
    return " + ".join(parts)


def parse_weight_formula(prompt):
    """从 prompt 的加权公式行解析权重(供 mock provider 与校准后的公式保持一致)。"""
    if not isinstance(prompt, str):
        return None
    m = re.search(r"\(([^()]*)\)\s*×\s*20", prompt)
    if not m:
        return None
    weights = {}
    for part in m.group(1).split("+"):
        mm = re.match(r"\s*([0-9.]+)\s*·\s*(\w+)\s*$", part)
        if not mm:
            return None
        weights[mm.group(2)] = float(mm.group(1))
    if set(weights.keys()) != set(SCORE_KEYS):
        return None
    return weights


def effective_prompt_version(calibration=None):
    """校准启用时 prompt 版本带校准版本,保证缓存 key 随 prompt 变化失效。"""
    if calibration and calibration.get("enabled") and calibration.get("version"):
        return f"{PROMPT_VERSION}+cal.{calibration['version']}"
    return PROMPT_VERSION


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def parse_json_strict(text):
    """严格 JSON 解析:拒绝空串、非 JSON、NaN/Infinity 常量。"""
    if not isinstance(text, str) or not text.strip():
        raise LLMValidationError("LLM 输出为空")
    try:
        data = json.loads(text.strip(), parse_constant=_reject_constant)
    except LLMValidationError:
        raise
    except (TypeError, ValueError) as e:
        raise LLMValidationError(f"LLM 输出不是合法 JSON: {e}")
    if not isinstance(data, dict):
        raise LLMValidationError("LLM 输出顶层必须是 JSON 对象")
    return data


def _reject_constant(value):
    raise LLMValidationError(f"LLM 输出包含非法 JSON 常量: {value}")


def validate_strong_result(data, weights=None):
    """校验强模型 rubric 输出;失败抛 LLMValidationError,不静默补全/编造。"""
    if not isinstance(data, dict):
        raise LLMValidationError("强模型输出必须是 JSON 对象")
    scores = data.get("scores")
    if not isinstance(scores, dict):
        raise LLMValidationError("缺少 scores 对象")
    clean_scores = {}
    for key in SCORE_KEYS:
        if key not in scores:
            raise LLMValidationError(f"scores 缺少维度: {key}")
        val = scores[key]
        if not _is_number(val):
            raise LLMValidationError(f"scores.{key} 必须是数字")
        if val < 0 or val > 5:
            raise LLMValidationError(f"scores.{key}={val} 越界(允许 0-5)")
        clean_scores[key] = val
    verdict = data.get("verdict")
    if verdict not in STRONG_VERDICTS:
        raise LLMValidationError(f"verdict 非法: {verdict!r}(允许 {'|'.join(STRONG_VERDICTS)})")
    quality = data.get("quality_score")
    if not _is_number(quality):
        raise LLMValidationError("quality_score 必须是数字")
    expected = weighted_quality(clean_scores, weights)
    if abs(float(quality) - expected) > QUALITY_TOLERANCE:
        raise LLMValidationError(
            f"quality_score={quality} 与加权公式计算值 {expected:.3f} 不一致"
            f"(容差 {QUALITY_TOLERANCE})"
        )
    tech_stack = data.get("tech_stack")
    if not isinstance(tech_stack, list) or not all(isinstance(t, str) for t in tech_stack):
        raise LLMValidationError("tech_stack 必须是字符串列表")
    evidence = data.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise LLMValidationError("evidence 必须是非空列表")
    for i, ev in enumerate(evidence):
        if not isinstance(ev, dict):
            raise LLMValidationError(f"evidence[{i}] 必须是对象")
        for field in ("claim", "quote", "level"):
            if not isinstance(ev.get(field), str) or not ev.get(field).strip():
                raise LLMValidationError(f"evidence[{i}].{field} 必须是非空字符串")
        if ev["level"] not in EVIDENCE_LEVELS:
            raise LLMValidationError(f"evidence[{i}].level 非法: {ev['level']!r}")
    reason = data.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise LLMValidationError("reason 必须是非空字符串")
    flags = data.get("unverified_flags")
    if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
        raise LLMValidationError("unverified_flags 必须是字符串列表")
    return data


def validate_cheap_result(data):
    """校验便宜模型 verdict 输出。"""
    if not isinstance(data, dict):
        raise LLMValidationError("便宜模型输出必须是 JSON 对象")
    verdict = data.get("verdict")
    if verdict not in STRONG_VERDICTS:
        raise LLMValidationError(f"cheap verdict 非法: {verdict!r}(允许 {'|'.join(STRONG_VERDICTS)})")
    reason = data.get("reason")
    if not isinstance(reason, str):
        raise LLMValidationError("cheap reason 必须是字符串")
    return data


def should_run_strong(cheap_result):
    """cheap 结果如何决定是否进入 strong:仅显式 no 跳过;strong_yes/weak_yes 进入。"""
    if not isinstance(cheap_result, dict):
        return True
    return cheap_result.get("verdict") != "no"


# ---------------- prompt 构造 ----------------
_STRONG_PROMPT = """你是技术尽职调查员。对一个 GitHub 项目,评估其「实质与趋势质量」,输出
结构化、可复现、有证据约束的结果。你的输出用于关注池排序与推送文案。

【注意:需求信号(语言方向需求 + 采用证据)已由上游 gate 判定,你不得重复评估就业前景,只评「实质与趋势质量」】

【评估对象】
- 项目: __FULL_NAME__
- gate 结果: __GATE_RESULT__
- 市场信号(该技术栈): __MARKET_SIGNAL__
- 归一化元数据(分位数,非原始数): __NORMALIZED_META__
- README 节选
__README_EXCERPT__

【证据纪律(违反即该维度判 0)】
1. 判断「实质」必须引用 README 原文(≤40字),并标证据等级:
   [SELF] 作者自述,未经独立验证
   [DATA] 可由公开数据验证(依赖方/commit/issue 等)
2. 形容词("blazingly fast"、"production-ready")不算证据。
3. 禁止预测"会不会火"。只评估"当前证据强度"。

【Rubric(0–5,锚点固定保证跨天一致)】
1. problem 问题真实性
   5=痛点可独立验证且有明确受害者(DATA)  3=仅作者描述(SELF)  1=伪需求
2. trend 技术栈趋势(以注入的市场信号为准,禁止用训练语料旧印象覆盖)
   5=市场信号 rising  3=neutral/unknown  1=declining
3. substance 实质/可迁移技能
   5=学到可迁移方法/架构(不绑特定公司)  3=有值但绑特定工具  1=列表/样板/营销壳
4. growth 增长真实性
   5=星标增长伴随 commit/依赖方协同证据(DATA)  3=只有 star  1=疑似脉冲/刷星
5. lifecycle 生命周期(服务「推新」)
   5=早期但已过最低证据门槛  3=已成熟(可学但非新)  1=太早无证据或已废弃

【输出:严格 JSON,不要多余文字】
{
  "tech_stack": ["..."],
  "scores": {"problem":0,"trend":0,"substance":0,"growth":0,"lifecycle":0},
  "quality_score": 0,
  "evidence": [{"claim":"...","quote":"...","level":"SELF|DATA"}],
  "reason": "一句话:它是什么 / 为什么可能值得你投入 / 一个风险",
  "verdict": "strong_yes | weak_yes | no",
  "unverified_flags": ["仅依赖作者自述的点"]
}

加权:quality_score =
  (__WEIGHT_FORMULA__) × 20

【工程约束】
- temperature = 0
- 同一 repo 若 (README SHA + 最新 commit SHA + release 数) 无变化,不重判,复用上次分数
"""

_CHEAP_PROMPT = """你是技术筛选助手。上游 gate 已判定该项目有需求信号(pass)。
你的唯一任务:判断它是否值得进入强模型 rubric 深判。不要评估就业前景,不要输出分数。

【项目】__FULL_NAME__
【语言/主题】__LANG_TOPICS__
【市场信号】__MARKET_SIGNAL__
【归一化元数据】__NORMALIZED_META__
【README 节选】
__README_EXCERPT__

【规则】
- 明显是列表/awesome/样板/营销壳/无实质内容 → "no"
- 有可验证的实质或趋势价值 → "weak_yes" 或 "strong_yes"
- 不确定 → "weak_yes"

【输出:严格 JSON,不要多余文字】
{"verdict": "strong_yes | weak_yes | no", "reason": "一句话理由"}
"""


def pulse_label(pulse):
    if pulse is None:
        return "none"
    if pulse > 0.7:
        return "high(>0.7)"
    if pulse > 0.5:
        return "mid(>0.5)"
    return "normal"


def _format_market_signal(lang, market):
    if not isinstance(market, dict):
        return "unknown(无市场信号表)"
    sig = market.get(lang or "")
    if not isinstance(sig, dict):
        return f"unknown(技术栈 {lang or '-'} 无信号)"
    return (f"stack={lang} level={sig.get('level')} source={sig.get('source') or '-'} "
            f"updated_at={sig.get('updated_at') or '-'}")


def _normalized_metadata(row):
    """只输出分位数/归一化量,不输出原始 stars/forks。"""
    bucket = row.get("bucket")
    bucket_txt = list(bucket) if isinstance(bucket, (list, tuple)) else bucket
    return {
        "trend_score": _round(row.get("trend_score")),
        "growth": _round(row.get("growth")),
        "adoption_growth": _round(row.get("adoption_growth")),
        "community": _round(row.get("community")),
        "pulse_label": pulse_label(row.get("pulse")),
        "is_proxy": bool(row.get("is_proxy")),
        "bucket": bucket_txt,
    }


def _round(v, nd=4):
    if _is_number(v):
        return round(float(v), nd)
    return None


def _meta_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def build_context(row, market=None, readme_excerpt=None, readme_sha=None,
                  latest_commit_sha=None, release_count=None):
    """从评分行构造 LLM 输入上下文(缺失保持 None/空,不伪造)。"""
    tier2 = row.get("tier2") or {}
    full_name = row.get("full_name")
    lang = row.get("lang") or row.get("language")
    gate_result = row.get("gate_result") or row.get("route")
    excerpt = readme_excerpt
    if excerpt is None:
        excerpt = row.get("readme_excerpt")
    if excerpt is None:
        excerpt = tier2.get("readme_excerpt")
    excerpt = (excerpt or "")[:MAX_README_EXCERPT]
    sha = readme_sha
    if sha is None:
        sha = row.get("readme_sha") or tier2.get("readme_sha")
    if sha is None and excerpt:
        sha = compute_readme_sha(excerpt)
    commit_sha = latest_commit_sha
    if commit_sha is None:
        commit_sha = row.get("latest_commit_sha") or tier2.get("latest_commit_sha")
    rel = release_count
    if rel is None:
        rel = row.get("release_count")
    if rel is None:
        rel = tier2.get("release_count")
    meta = row.get("normalized_metadata")
    if meta is None:
        meta = _normalized_metadata(row)
    topics = row.get("topics") or tier2.get("topics") or []
    return {
        "full_name": full_name,
        "lang": lang,
        "topics": topics,
        "gate_result": gate_result,
        "market_signal": (market or {}).get(lang) if isinstance(market, dict) else None,
        "market_signal_text": _format_market_signal(lang, market),
        "normalized_metadata": meta,
        "readme_excerpt": excerpt,
        "readme_sha": sha,
        "latest_commit_sha": commit_sha,
        "release_count": rel,
    }


def format_few_shot_section(examples):
    """把已标注反馈样本格式化为 prompt 独立示例区(仅真实 labels/明确 fixture)。"""
    if not examples:
        return ""
    lines = ["", "【示例(来自已标注反馈; 独立示例区,仅作标定参考,不是当前评估对象)】"]
    for i, ex in enumerate(examples, 1):
        line = (f"示例{i}: 项目={ex.get('full_name')} 用户反馈={ex.get('signal')} "
                f"来源={ex.get('source')} 日期={ex.get('date')}")
        ref = ex.get("reference")
        if ref:
            tag = "(mock参考,非真实LLM)" if ex.get("reference_mock") else ""
            line += f" 参考输出{tag}=" + json.dumps(ref, ensure_ascii=False, sort_keys=True)
        lines.append(line)
    return "\n".join(lines)


def build_strong_prompt(ctx, calibration=None):
    meta_txt = _meta_json(ctx.get("normalized_metadata") or {})
    market_txt = ctx.get("market_signal_text")
    if not market_txt:
        sig = ctx.get("market_signal")
        if isinstance(sig, dict):
            market_txt = (f"stack={ctx.get('lang')} level={sig.get('level')} "
                          f"source={sig.get('source') or '-'} updated_at={sig.get('updated_at') or '-'}")
        else:
            market_txt = _format_market_signal(ctx.get("lang"), None)
    excerpt = ctx.get("readme_excerpt") or "(README 节选缺失)"
    cal = calibration if (calibration and calibration.get("enabled")) else None
    weights = (cal or {}).get("quality_weights") or SCORE_WEIGHTS
    prompt = (_STRONG_PROMPT
              .replace("__FULL_NAME__", str(ctx.get("full_name") or ""))
              .replace("__GATE_RESULT__", str(ctx.get("gate_result") or ""))
              .replace("__MARKET_SIGNAL__", str(market_txt))
              .replace("__NORMALIZED_META__", meta_txt)
              .replace("__README_EXCERPT__", excerpt)
              .replace("__WEIGHT_FORMULA__", format_weight_formula(weights)))
    if cal and cal.get("few_shot"):
        prompt += format_few_shot_section(cal["few_shot"])
    return prompt


def build_cheap_prompt(ctx):
    meta_txt = _meta_json(ctx.get("normalized_metadata") or {})
    market_txt = ctx.get("market_signal_text") or _format_market_signal(ctx.get("lang"), None)
    lang_topics = f"{ctx.get('lang') or '-'} / {', '.join(ctx.get('topics') or []) or '-'}"
    excerpt = ctx.get("readme_excerpt") or "(README 节选缺失)"
    return (_CHEAP_PROMPT
            .replace("__FULL_NAME__", str(ctx.get("full_name") or ""))
            .replace("__LANG_TOPICS__", lang_topics)
            .replace("__MARKET_SIGNAL__", str(market_txt))
            .replace("__NORMALIZED_META__", meta_txt)
            .replace("__README_EXCERPT__", excerpt))


# ---------------- 趋势综合解读(助手) ----------------

def build_trend_prompt(report, market=None):
    """把日报内容拼成一段供 LLM 综合解读的上下文。"""
    lines = [f"日期: {report.get('date')}"]
    columns = report.get("columns") or {}
    for label, key in (("值得关注(有需求信号)", "familiar"), ("新热点(需求待确认)", "new_faces")):
        items = columns.get(key) or []
        if not items:
            continue
        lines.append(f"{label}:")
        for r in items[:5]:
            desc = r.get("description") or ""
            lines.append(f"- {r['full_name']} ({r.get('lang') or '?'})" + (f": {desc}" if desc else ""))
    if market:
        sigs = [f"{k}={v.get('level')}" for k, v in sorted(market.items()) if isinstance(v, dict)]
        if sigs:
            lines.append("语言需求信号: " + ", ".join(sigs))
    lines.append("请用中文 2-3 句话总结今天的 GitHub 趋势:哪些方向在涨、为什么值得关注、对学习者/求职者有什么建议。直接输出解读正文,不要标题、不要列表。")
    return "\n".join(lines)


def summarize_trends(report, market, provider, cfg=None):
    """综合当天趋势生成一段「今日解读」。LLM 不可用/失败时返回 None(可选功能,不影响主流程)。"""
    if not provider or not provider.available():
        return None
    if getattr(provider, "name", None) == "mock":
        return "（mock 解读）今日趋势集中在几个热门语言方向,详见榜单。配置真实 LLM 后可获得真正的趋势解读。"
    prompt = build_trend_prompt(report, market)
    model = getattr(provider, "strong_model", None) or "strong"
    try:
        text = provider.chat(
            [{"role": "system", "content": "你是技术趋势分析助手,用简洁中文输出今日趋势解读。"},
             {"role": "user", "content": prompt}],
            model=model, temperature=0,
            timeout=getattr(cfg, "llm_timeout", 30) if cfg else 30)
        text = (text or "").strip()
        return text or None
    except Exception:
        return None


# ---------------- 缓存 key ----------------
def compute_readme_sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def make_cache_key(ctx, stage, prompt_version, model, calibration_version=""):
    """缓存 key:README SHA + 最新 commit SHA + release 数 + prompt 版本(+校准版本/项目/阶段/模型)。"""
    payload = {
        "full_name": ctx.get("full_name"),
        "stage": stage,
        "prompt_version": prompt_version,
        "model": model,
        "readme_sha": ctx.get("readme_sha") or "",
        "commit_sha": ctx.get("latest_commit_sha") or "",
        "release_count": ctx.get("release_count"),
    }
    if calibration_version:
        payload["calibration_version"] = calibration_version
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------- providers ----------------
class BaseProvider:
    name = "base"
    cheap_model = None
    strong_model = None

    def available(self):
        return False

    def status(self):
        return "unavailable"

    def chat(self, messages, model=None, temperature=0, timeout=30):
        raise LLMError("provider 未实现")


class UnavailableProvider(BaseProvider):
    """无 key/未配置:明确 unavailable,不伪造任何结果。"""
    name = "unavailable"

    def __init__(self, cheap_model=None, strong_model=None):
        self.cheap_model = cheap_model
        self.strong_model = strong_model

    def available(self):
        return False

    def status(self):
        return "unavailable"

    def chat(self, messages, model=None, temperature=0, timeout=30):
        raise LLMError("LLM 未配置(缺少环境变量 LLM_API_KEY)")


class OpenAICompatibleProvider(BaseProvider):
    """OpenAI-compatible Chat Completions provider(标准库 urllib)。"""
    name = "openai_compatible"

    def __init__(self, api_key, api_base, cheap_model, strong_model,
                 urlopen_fn=None, timeout=30):
        self._api_key = api_key
        self.api_base = (api_base or "").rstrip("/")
        self.cheap_model = cheap_model
        self.strong_model = strong_model
        self._urlopen = urlopen_fn
        self.timeout = timeout

    def available(self):
        return bool(self._api_key and self.api_base)

    def status(self):
        return "configured" if self.available() else "unavailable"

    def chat(self, messages, model=None, temperature=0, timeout=None):
        if not self.available():
            raise LLMError("LLM 未配置(缺少 LLM_API_KEY 或 LLM_API_BASE)")
        url = f"{self.api_base}/chat/completions"
        payload = {
            "model": model or self.strong_model,
            "messages": messages,
            "temperature": 0 if temperature is None else temperature,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
                "User-Agent": "trend-agent-v5",
            },
            method="POST",
        )
        opener = self._urlopen or urllib.request.urlopen
        try:
            with opener(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:200]
            except Exception:
                pass
            # 错误信息不含 key/Authorization
            raise LLMError(f"LLM HTTP {e.code}: {detail or e.reason}")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise LLMError(f"LLM 网络/超时错误: {reason}")
        try:
            body = json.loads(raw.decode("utf-8", "replace") if raw else "{}")
        except ValueError:
            raise LLMError("LLM HTTP 响应不是 JSON")
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("LLM 响应缺少 choices[0].message.content")
        if not isinstance(content, str):
            raise LLMError("LLM 响应 content 不是字符串")
        return content


def _extract_full_name(prompt):
    for line in prompt.splitlines():
        line = line.strip()
        if line.startswith("- 项目:"):
            return line.split(":", 1)[1].strip()
        if line.startswith("【项目】"):
            return line.replace("【项目】", "", 1).strip()
    return "unknown/unknown"


class MockLLMProvider(BaseProvider):
    """确定性 mock provider:仅离线端到端/测试;输出明确标记 mock,不冒充真实 LLM。"""
    name = "mock"

    def __init__(self, cheap_model="mock-cheap", strong_model="mock-strong",
                 responses=None):
        self.cheap_model = cheap_model
        self.strong_model = strong_model
        # responses: {("cheap"|"strong", full_name): json_str | dict | callable(prompt)->str}
        # 或 {"cheap": ..., "strong": ...} 全局覆盖(测试用)
        self.responses = responses or {}
        self.calls = []
        self.prompts = []

    def available(self):
        return True

    def status(self):
        return "mock"

    def _stage(self, prompt):
        if "stage=cheap" in prompt or "不要输出分数" in prompt:
            return "cheap"
        return "strong"

    def _mock_strong(self, full_name, weights=None):
        h = int(hashlib.sha256((full_name or "unknown").encode("utf-8")).hexdigest(), 16)
        scores = {}
        for i, key in enumerate(SCORE_KEYS):
            scores[key] = 1 + ((h >> (4 * i)) % 5)
        quality = weighted_quality(scores, weights)
        verdict = "strong_yes" if quality >= 70 else ("weak_yes" if quality >= 45 else "no")
        return {
            "tech_stack": ["mock"],
            "scores": scores,
            "quality_score": quality,
            "evidence": [{
                "claim": "README 描述了项目用途(mock)",
                "quote": "mock README excerpt",
                "level": "SELF",
            }],
            "reason": "mock 评判(非真实 LLM): 仅用于离线链路验证 / 无真实证据 / 风险: 结果不可用于决策",
            "verdict": verdict,
            "unverified_flags": ["mock 输出,不代表真实 LLM 判断"],
        }

    def chat(self, messages, model=None, temperature=0, timeout=30):
        prompt = "\n".join(str(m.get("content") or "") for m in (messages or []))
        self.prompts.append(prompt)
        stage = self._stage(prompt)
        full_name = _extract_full_name(prompt)
        self.calls.append({"stage": stage, "full_name": full_name, "model": model,
                           "temperature": temperature})
        resp = self.responses.get((stage, full_name))
        if resp is None:
            resp = self.responses.get(stage)
        if resp is not None:
            if callable(resp):
                resp = resp(prompt)
            if isinstance(resp, str):
                return resp
            return json.dumps(resp, ensure_ascii=False)
        if stage == "cheap":
            return json.dumps({
                "verdict": "weak_yes",
                "reason": "mock: 进入强模型 rubric(非真实 LLM)",
            }, ensure_ascii=False)
        return json.dumps(self._mock_strong(full_name, parse_weight_formula(prompt)),
                          ensure_ascii=False)


class MultiProviderHub(BaseProvider):
    """LLM 底座:cheap/strong 可来自不同 OpenAI-compatible provider。

    key 只是调用凭证;provider 由配置文件声明,key 从各自 api_key_env 读取。
    """

    name = "registry"

    def __init__(self, endpoints, cheap_model, strong_model):
        self.endpoints = endpoints      # {model_ref: (OpenAICompatibleProvider, actual_model)}
        self.cheap_model = cheap_model  # 缓存/展示用的引用名,如 deepseek:deepseek-flash
        self.strong_model = strong_model

    def _route(self, model):
        if model in self.endpoints:
            return self.endpoints[model]
        # 兜底:cheap/strong 引用名等价路由
        if model == self.cheap_model and self.cheap_model in self.endpoints:
            return self.endpoints[self.cheap_model]
        if model == self.strong_model and self.strong_model in self.endpoints:
            return self.endpoints[self.strong_model]
        return None

    def available(self):
        cheap = self._route(self.cheap_model)
        return bool(cheap) and cheap[0].available()

    def status(self):
        cheap = self._route(self.cheap_model)
        strong = self._route(self.strong_model)
        cheap_ok = bool(cheap) and cheap[0].available()
        strong_ok = bool(strong) and strong[0].available()
        if cheap_ok and strong_ok:
            return "configured"
        if cheap_ok:
            return "partial_strong"
        if strong_ok:
            return "partial_cheap"
        return "unavailable"

    def chat(self, messages, model=None, temperature=0, timeout=None):
        route = self._route(model)
        if route is None:
            raise LLMError(f"LLM 底座未配置 model 路由: {model}")
        provider, actual_model = route
        return provider.chat(messages, model=actual_model, temperature=temperature, timeout=timeout)


def _legacy_provider(env, cfg, cheap_model, strong_model, urlopen_fn):
    api_key = env.get(ENV_API_KEY)
    if not api_key:
        return UnavailableProvider(cheap_model=cheap_model, strong_model=strong_model)
    api_base = env.get(ENV_API_BASE) or getattr(cfg, "llm_api_base", None) or "https://api.openai.com/v1"
    timeout = getattr(cfg, "llm_timeout", 30) or 30
    return OpenAICompatibleProvider(api_key, api_base, cheap_model, strong_model,
                                    urlopen_fn=urlopen_fn, timeout=timeout)


def _build_registry(env, cfg, specs, cheap_model, strong_model, urlopen_fn):
    timeout = getattr(cfg, "llm_timeout", 30) or 30
    providers = {}
    for spec in specs:
        if not isinstance(spec, dict) or not spec.get("name"):
            raise LLMError("llm_providers 每项必须含 name")
        name = str(spec["name"]).strip()
        base_url = (spec.get("base_url") or "").rstrip("/")
        models = spec.get("models") or {}
        key = env.get(spec.get("api_key_env") or "") or env.get(ENV_API_KEY)
        provider = OpenAICompatibleProvider(
            key, base_url,
            models.get("cheap") or cheap_model,
            models.get("strong") or strong_model,
            urlopen_fn=urlopen_fn, timeout=timeout)
        provider.spec_name = name
        providers[name] = provider

    stage = getattr(cfg, "llm_stage", None) or {}

    def resolve(ref, fallback_attr):
        if not ref:
            name, provider = next(iter(providers.items()))
            return provider, getattr(provider, fallback_attr)
        if ":" in ref:
            pname, _, model = ref.partition(":")
            pname = pname.strip()
            model = model.strip()
        else:
            if len(providers) != 1:
                raise LLMError(
                    f"多 provider 需要显式 provider 前缀,如 'provider:model'(got {ref!r})")
            pname, model = next(iter(providers)), ref.strip()
        provider = providers.get(pname)
        if provider is None:
            raise LLMError(f"未知 LLM provider: {pname}")
        return provider, model

    cheap_p, cheap_m = resolve(stage.get("cheap"), "cheap_model")
    strong_p, strong_m = resolve(stage.get("strong"), "strong_model")
    cheap_ref = f"{cheap_p.spec_name}:{cheap_m}"
    strong_ref = f"{strong_p.spec_name}:{strong_m}"
    endpoints = {cheap_ref: (cheap_p, cheap_m), strong_ref: (strong_p, strong_m)}
    return MultiProviderHub(endpoints, cheap_ref, strong_ref)


def get_provider(env=None, mock=False, cfg=None, urlopen_fn=None):
    """按环境变量/配置选择 provider;无 key 返回 UnavailableProvider。

    - 未配置 llm_providers:沿用旧行为(单一 LLM_API_KEY/LLM_API_BASE)。
    - 配置 llm_providers:构建多 provider 底座,cheap/strong 可路由到不同 provider。
    """
    env = os.environ if env is None else env
    cheap_model = env.get(ENV_CHEAP_MODEL) or getattr(cfg, "llm_cheap_model", None) or "gpt-4o-mini"
    strong_model = env.get(ENV_STRONG_MODEL) or getattr(cfg, "llm_strong_model", None) or "gpt-4o"
    if mock:
        return MockLLMProvider(cheap_model=f"mock-{cheap_model}", strong_model=f"mock-{strong_model}")
    specs = getattr(cfg, "llm_providers", None) or []
    if not specs:
        return _legacy_provider(env, cfg, cheap_model, strong_model, urlopen_fn)
    return _build_registry(env, cfg, specs, cheap_model, strong_model, urlopen_fn)


def llm_status(provider):
    return provider.status() if provider is not None else "unavailable"


# ---------------- 两级编排 ----------------
def _call_validated(provider, stage, prompt, model, validator, cfg):
    """调用 provider + 严格校验,失败重试;返回 (result, errors, error_kind)。"""
    retries = getattr(cfg, "llm_max_retries", 1) if cfg is not None else 1
    timeout = getattr(cfg, "llm_timeout", 30) if cfg is not None else 30
    attempts = max(int(retries), 0) + 1
    errors = []
    last_kind = None
    messages = [
        {"role": "system", "content": f"stage={stage}; temperature=0; 严格 JSON"},
        {"role": "user", "content": prompt},
    ]
    for attempt in range(attempts):
        try:
            text = provider.chat(messages, model=model, temperature=0, timeout=timeout)
            data = parse_json_strict(text)
            result = validator(data)
            return result, errors, None
        except LLMValidationError as e:
            last_kind = "validation"
            errors.append(f"attempt {attempt + 1}: validation: {e}")
        except LLMError as e:
            last_kind = "provider"
            errors.append(f"attempt {attempt + 1}: provider: {e}")
        except Exception as e:  # provider 实现异常也降级记录,不编造结果
            last_kind = "provider"
            errors.append(f"attempt {attempt + 1}: provider: {type(e).__name__}: {e}")
    return None, errors, last_kind


def _resolve_repo_id(conn, ctx, repo_id=None):
    if repo_id is not None:
        return repo_id
    if conn is None or not ctx.get("full_name"):
        return None
    repo = storage.get_repo(conn, ctx["full_name"])
    return repo["id"] if repo else None


def judge_repo(conn, ctx, provider, date=None, cfg=None, repo_id=None, calibration=None):
    """对单个 gate=pass 项目执行 cheap → strong 两级评判(含缓存/校验/降级)。

    calibration: 可选离线校准设置(仅 enabled+ready 时生效:校准权重/few-shot/prompt+缓存版本)。
    为 None 或未启用时行为与 v5 基线完全一致。
    """
    gate_result = ctx.get("gate_result")
    if gate_result != "pass":
        return {
            "status": "not_applicable",
            "llm_status": llm_status(provider),
            "reason": f"gate={gate_result}; 仅 pass 执行 LLM 评判",
            "strong": None, "cheap": None, "errors": [],
        }
    status = llm_status(provider)
    if provider is None or not provider.available():
        return {
            "status": "unavailable",
            "llm_status": "unavailable",
            "reason": "LLM 未配置(缺少 LLM_API_KEY),不伪造 verdict/分数",
            "strong": None, "cheap": None, "errors": [],
        }
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rid = _resolve_repo_id(conn, ctx, repo_id)
    strong_model = getattr(provider, "strong_model", None) or "strong"
    cheap_model = getattr(provider, "cheap_model", None) or "cheap"
    cal = calibration if (calibration and calibration.get("enabled")
                          and calibration.get("ready", True)) else None
    quality_weights = (cal.get("quality_weights") if cal else None) or SCORE_WEIGHTS
    prompt_version = effective_prompt_version(cal)
    cal_version = (cal.get("version") or "") if cal else ""
    strong_key = make_cache_key(ctx, "strong", prompt_version, strong_model,
                                calibration_version=cal_version)
    strong_prompt = build_strong_prompt(ctx, calibration=cal)

    # 1) 强模型缓存命中:相同 README SHA + commit SHA + release 数 + prompt 版本复用
    if conn is not None:
        cached = storage.get_llm_cache(conn, strong_key)
        if cached and cached.get("result") is not None:
            try:
                result = validate_strong_result(cached["result"], weights=quality_weights)
                if rid is not None:
                    storage.save_llm_judgment(
                        conn, rid, date, "strong", "cached", cache_key=strong_key,
                        verdict=result.get("verdict"),
                        quality_score=result.get("quality_score"), result=result)
                return {
                    "status": "cached",
                    "llm_status": status,
                    "cache_key": strong_key,
                    "strong": result,
                    "cheap": None,
                    "errors": [],
                    "provider": provider.name,
                    "prompt_version": prompt_version,
                    "calibration_version": cal_version or None,
                }
            except LLMValidationError:
                pass  # 缓存内容损坏则忽略并重判

    errors = []
    cheap_result = None
    cheap_status = None
    cheap_key = make_cache_key(ctx, "cheap", CHEAP_PROMPT_VERSION, cheap_model,
                               calibration_version=cal_version)

    # 2) 便宜模型 verdict(可缓存)
    if conn is not None:
        cached_cheap = storage.get_llm_cache(conn, cheap_key)
        if cached_cheap and cached_cheap.get("result") is not None:
            try:
                cheap_result = validate_cheap_result(cached_cheap["result"])
                cheap_status = "cached"
            except LLMValidationError:
                cheap_result = None
    if cheap_result is None:
        cheap_result, cheap_errors, cheap_kind = _call_validated(
            provider, "cheap", build_cheap_prompt(ctx), cheap_model,
            validate_cheap_result, cfg)
        errors.extend(cheap_errors)
        if cheap_result is not None:
            cheap_status = "ok"
            if conn is not None:
                storage.put_llm_cache(conn, cheap_key, cheap_result, "cheap", CHEAP_PROMPT_VERSION,
                                      cheap_model, provider=provider.name,
                                      full_name=ctx.get("full_name"),
                                      readme_sha=ctx.get("readme_sha"),
                                      commit_sha=ctx.get("latest_commit_sha"),
                                      release_count=ctx.get("release_count"))
        else:
            cheap_status = cheap_kind or "error"
            if rid is not None and conn is not None:
                storage.save_llm_judgment(conn, rid, date, "cheap", cheap_status,
                                          cache_key=cheap_key, error="; ".join(cheap_errors))
    if rid is not None and conn is not None and cheap_result is not None:
        storage.save_llm_judgment(conn, rid, date, "cheap", cheap_status, cache_key=cheap_key,
                                  verdict=cheap_result.get("verdict"), result=cheap_result,
                                  error="; ".join(errors) if errors else None)

    # 3) cheap 决策:显式 no → 跳过 strong;失败 → 保守直通 strong(已记录错误)
    if cheap_result is not None and not should_run_strong(cheap_result):
        return {
            "status": "skipped_cheap_no",
            "llm_status": status,
            "cheap_status": cheap_status,
            "cache_key": strong_key,
            "cheap": cheap_result,
            "strong": None,
            "errors": errors,
            "provider": provider.name,
        }

    # 4) 强模型 rubric(重试 + 校验;失败记录错误,不编造)
    validator = lambda data: validate_strong_result(data, weights=quality_weights)  # noqa: E731
    strong_result, strong_errors, strong_kind = _call_validated(
        provider, "strong", strong_prompt, strong_model, validator, cfg)
    errors.extend(strong_errors)
    if strong_result is None:
        if rid is not None and conn is not None:
            storage.save_llm_judgment(conn, rid, date, "strong", strong_kind or "error",
                                      cache_key=strong_key, error="; ".join(strong_errors))
        return {
            "status": strong_kind or "error",
            "llm_status": status,
            "cheap_status": cheap_status,
            "cache_key": strong_key,
            "cheap": cheap_result,
            "strong": None,
            "errors": errors,
            "provider": provider.name,
        }
    if conn is not None:
        storage.put_llm_cache(conn, strong_key, strong_result, "strong", prompt_version,
                              strong_model, provider=provider.name,
                              full_name=ctx.get("full_name"),
                              readme_sha=ctx.get("readme_sha"),
                              commit_sha=ctx.get("latest_commit_sha"),
                              release_count=ctx.get("release_count"))
        if rid is not None:
            storage.save_llm_judgment(conn, rid, date, "strong", "ok", cache_key=strong_key,
                                      verdict=strong_result.get("verdict"),
                                      quality_score=strong_result.get("quality_score"),
                                      result=strong_result,
                                      error="; ".join(errors) if errors else None)
    return {
        "status": "ok",
        "llm_status": status,
        "cheap_status": cheap_status,
        "cache_key": strong_key,
        "cheap": cheap_result,
        "strong": strong_result,
        "errors": errors,
        "provider": provider.name,
        "prompt_version": prompt_version,
        "calibration_version": cal_version or None,
    }


def judge_rows(conn, rows, provider, date=None, cfg=None, market=None, calibration=None):
    """对评分行批量执行 LLM 评判:只对 gate=pass 调用 provider;返回 {full_name: result}。"""
    out = {}
    for row in rows:
        gate_result = row.get("gate_result") or row.get("route")
        if gate_result != "pass":
            out[row.get("full_name")] = {
                "status": "not_applicable",
                "llm_status": llm_status(provider),
                "reason": f"gate={gate_result}; 仅 pass 执行 LLM 评判",
                "strong": None, "cheap": None, "errors": [],
            }
            continue
        ctx = row.get("llm_context") or build_context(row, market=market)
        res = judge_repo(conn, ctx, provider, date=date, cfg=cfg,
                         repo_id=row.get("repo_id"), calibration=calibration)
        out[row.get("full_name")] = res
    return out
