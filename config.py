"""集中配置:默认值、配置文件(JSON)与环境变量覆盖。纯标准库。"""
import json
import os
from dataclasses import dataclass, field, fields
from datetime import datetime

# 保守默认值,均待真实数据校准(见 REPORT.md)
# adoption_min_dependents 已于 2026-12-22 重校:libraries.io 关停后改为 github_html("Used by
# repositories")口径。实测 30 个真实 trending 仓库(created<=90d, stars 200..5000)中 0 个
# dependents>=10(27 个为 0、3 个为 1-2),原默认 10 在新口径下不可达,故下调为 1
# ("至少有一个真实依赖方")。
# adoption_min_downloads 同日重校:实测 40 个真实 trending 仓库,downloads 呈双峰分布
# (0 有 16 / 1-999 有 2 / 1000-9999 有 1 / >=10000 有 21),阈值 1000 落在两峰空档、与 10000
# 几乎等价(仅差 1 个),故保持 1000 不变。注意:downloads 是 release asset 累计下载,只对发布
# 二进制 release 的仓库有意义,且与 stars 一样可能被刷量污染。
DEFAULT_ADOPTION_MIN_DEPENDENTS = 1
DEFAULT_ADOPTION_MIN_DOWNLOADS = 1000
DEFAULT_STALE_DAYS = 30                  # market_signal 超过该天数视为过期 → gate unknown
DEFAULT_TOP_N = 40
DEFAULT_TIER2_N = 30
DEFAULT_WINDOW_DAYS = 90
DEFAULT_SEARCH_MAX_QUERIES = 10          # 未认证 Search 10/min
AUTH_SEARCH_MAX_QUERIES = 30
DEFAULT_DAILY_NEW_FACES = 5              # daily 新面孔(unknown)配额上限(4-5)
DEFAULT_DAILY_FAMILIAR = 3               # daily 熟悉项(pass)配额上限(2-3)
DEFAULT_DAILY_EXPLORE = 2                # daily 探索项配额上限(1-2)
DEFAULT_LLM_API_BASE = "https://api.openai.com/v1"
DEFAULT_LLM_CHEAP_MODEL = "gpt-4o-mini"
DEFAULT_LLM_STRONG_MODEL = "gpt-4o"
DEFAULT_LLM_MAX_RETRIES = 1
DEFAULT_LLM_TIMEOUT = 30
DEFAULT_REPORT_DIR = os.path.join("logs", "reports")

# ---- M3: 画像/飞轮/校准/调度 默认值(均可在 --config JSON 或环境变量覆盖) ----
DEFAULT_EXPLORE_BUDGET_DEFAULT = 2       # 探索预算基线(与 daily_explore 默认一致)
DEFAULT_FLYWHEEL_WINDOW_DAYS = 30        # 正向/负向反馈统计窗口(天)
DEFAULT_FLYWHEEL_PROMOTE_MIN_POSITIVE = 2  # 窗口内 up/star 达到该数 → 晋升关注池
DEFAULT_FLYWHEEL_NEGATIVE_ELIMINATE = 2    # 窗口内 down 达到该数 → 淘汰关注池项目
DEFAULT_FLYWHEEL_IDLE_DAYS = 14          # 关注池项目超过该天数无互动 → 降级(移出激活)
DEFAULT_FLYWHEEL_EXPLORE_BUDGET_MIN = 1  # 淘汰时探索预算下限
DEFAULT_FLYWHEEL_EXPLORE_BUDGET_MAX = 3  # 探索预算上限
DEFAULT_CALIBRATION_MIN_SAMPLES = 8      # 离线校准最少样本数(不足 → pending)
DEFAULT_CALIBRATION_FEWSHOT_MAX = 3      # few-shot 示例上限
DEFAULT_SCHEDULER_DAILY_TIME = "09:00"   # 每日任务时间(HH:MM,本地时间)
DEFAULT_SCHEDULER_WEEKLY_DAY = "sun"     # 每周任务星期(mon..sun)
DEFAULT_SCHEDULER_WEEKLY_TIME = "10:00"  # 每周任务时间(HH:MM,本地时间)
DEFAULT_SCHEDULER_LOG_PATH = os.path.join("logs", "scheduler.log")
DEFAULT_SCHEDULER_POLL_SECONDS = 60      # --loop 轮询间隔


@dataclass
class AgentConfig:
    top_n: int = DEFAULT_TOP_N
    tier2_n: int = DEFAULT_TIER2_N
    window_days: int = DEFAULT_WINDOW_DAYS
    skip_tier2: bool = False
    offline: bool = False
    adoption_min_dependents: int = DEFAULT_ADOPTION_MIN_DEPENDENTS
    adoption_min_downloads: int = DEFAULT_ADOPTION_MIN_DOWNLOADS
    stale_days: int = DEFAULT_STALE_DAYS
    search_max_queries: int = DEFAULT_SEARCH_MAX_QUERIES
    tier2_budget_calls: int = 0             # 0 表示不额外限制(仅由上层额度控制)
    db_path: str = ""
    daily_new_faces: int = DEFAULT_DAILY_NEW_FACES
    daily_familiar: int = DEFAULT_DAILY_FAMILIAR
    daily_explore: int = DEFAULT_DAILY_EXPLORE
    report_dir: str = DEFAULT_REPORT_DIR
    llm_api_base: str = DEFAULT_LLM_API_BASE
    llm_cheap_model: str = DEFAULT_LLM_CHEAP_MODEL
    llm_strong_model: str = DEFAULT_LLM_STRONG_MODEL
    llm_max_retries: int = DEFAULT_LLM_MAX_RETRIES
    llm_timeout: int = DEFAULT_LLM_TIMEOUT
    # LLM 底座:多 provider(OpenAI-compatible)与 stage 路由。
    # llm_providers: [{"name","base_url","api_key_env","models":{"cheap","strong"}}]
    # llm_stage: {"cheap": "provider:model", "strong": "provider:model"}
    llm_providers: list = field(default_factory=list)
    llm_stage: dict = field(default_factory=dict)
    # M3: 画像/飞轮/校准/调度
    explore_budget_default: int = DEFAULT_EXPLORE_BUDGET_DEFAULT
    flywheel_window_days: int = DEFAULT_FLYWHEEL_WINDOW_DAYS
    flywheel_promote_min_positive: int = DEFAULT_FLYWHEEL_PROMOTE_MIN_POSITIVE
    flywheel_negative_eliminate: int = DEFAULT_FLYWHEEL_NEGATIVE_ELIMINATE
    flywheel_idle_days: int = DEFAULT_FLYWHEEL_IDLE_DAYS
    flywheel_explore_budget_min: int = DEFAULT_FLYWHEEL_EXPLORE_BUDGET_MIN
    flywheel_explore_budget_max: int = DEFAULT_FLYWHEEL_EXPLORE_BUDGET_MAX
    calibration_min_samples: int = DEFAULT_CALIBRATION_MIN_SAMPLES
    calibration_fewshot_max: int = DEFAULT_CALIBRATION_FEWSHOT_MAX
    scheduler_daily_time: str = DEFAULT_SCHEDULER_DAILY_TIME
    scheduler_weekly_day: str = DEFAULT_SCHEDULER_WEEKLY_DAY
    scheduler_weekly_time: str = DEFAULT_SCHEDULER_WEEKLY_TIME
    scheduler_log_path: str = DEFAULT_SCHEDULER_LOG_PATH
    scheduler_poll_seconds: int = DEFAULT_SCHEDULER_POLL_SECONDS


_ENV_INT = {
    "ADOPTION_MIN_DEPENDENTS": "adoption_min_dependents",
    "ADOPTION_MIN_DOWNLOADS": "adoption_min_downloads",
    "TREND_AGENT_STALE_DAYS": "stale_days",
    "TREND_AGENT_TOP_N": "top_n",
    "TREND_AGENT_TIER2_N": "tier2_n",
    "TREND_AGENT_WINDOW_DAYS": "window_days",
    "TREND_AGENT_SEARCH_MAX_QUERIES": "search_max_queries",
    "DAILY_NEW_FACES": "daily_new_faces",
    "DAILY_FAMILIAR": "daily_familiar",
    "DAILY_EXPLORE": "daily_explore",
    "LLM_MAX_RETRIES": "llm_max_retries",
    "LLM_TIMEOUT": "llm_timeout",
    "FLYWHEEL_WINDOW_DAYS": "flywheel_window_days",
    "FLYWHEEL_PROMOTE_MIN_POSITIVE": "flywheel_promote_min_positive",
    "FLYWHEEL_NEGATIVE_ELIMINATE": "flywheel_negative_eliminate",
    "FLYWHEEL_IDLE_DAYS": "flywheel_idle_days",
    "CALIBRATION_MIN_SAMPLES": "calibration_min_samples",
    "SCHEDULER_POLL_SECONDS": "scheduler_poll_seconds",
}

_ENV_STR = {
    "LLM_API_BASE": "llm_api_base",
    "LLM_CHEAP_MODEL": "llm_cheap_model",
    "LLM_STRONG_MODEL": "llm_strong_model",
    "TREND_AGENT_REPORT_DIR": "report_dir",
    "SCHEDULER_DAILY_TIME": "scheduler_daily_time",
    "SCHEDULER_WEEKLY_DAY": "scheduler_weekly_day",
    "SCHEDULER_WEEKLY_TIME": "scheduler_weekly_time",
    "SCHEDULER_LOG_PATH": "scheduler_log_path",
}


def _coerce_int(name, value):
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"配置项 {name} 需要整数,得到 {value!r}")
    return v


def _coerce_bool(name, value):
    """严格解析布尔:只接受真布尔,或 true/false 字符串(容错大小写)。

    绝不能用 bool(v)——bool("false") == True,会把字符串 "false" 静默反转。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"配置项 {name} 需要布尔值(true/false),得到 {value!r}")


def load_config(config_path=None, env=None):
    """读取 JSON 配置文件(可选)+ 环境变量覆盖;CLI 参数由调用方再覆盖。"""
    env = os.environ if env is None else env
    cfg = AgentConfig()
    if config_path:
        with open(config_path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置文件必须是 JSON 对象")
        # 允许用可读的嵌套 "llm" 段声明 providers/stage,归一化为顶层字段
        if isinstance(data.get("llm"), dict):
            llm = data.pop("llm")
            if "providers" in llm:
                data["llm_providers"] = llm["providers"]
            if "stage" in llm:
                data["llm_stage"] = llm["stage"]
        valid = {f.name for f in fields(AgentConfig)}
        for k, v in data.items():
            if k not in valid:
                raise ValueError(f"未知配置项: {k}")
            if isinstance(getattr(cfg, k), bool):
                setattr(cfg, k, _coerce_bool(k, v))
            elif isinstance(getattr(cfg, k), int):
                setattr(cfg, k, _coerce_int(k, v))
            else:
                setattr(cfg, k, v)
    for env_key, attr in _ENV_INT.items():
        if env.get(env_key):
            setattr(cfg, attr, _coerce_int(env_key, env[env_key]))
    for env_key, attr in _ENV_STR.items():
        if env.get(env_key):
            setattr(cfg, attr, env[env_key])
    if cfg.top_n < 0:
        raise ValueError("top_n 不能为负")
    if cfg.tier2_n < 0:
        raise ValueError("tier2_n 不能为负")
    if cfg.window_days < 1:
        raise ValueError("window_days 必须 >= 1")
    if cfg.adoption_min_dependents < 0 or cfg.adoption_min_downloads < 0:
        raise ValueError("adoption 门槛不能为负")
    if cfg.stale_days < 1:
        raise ValueError("stale_days 必须 >= 1")
    if cfg.search_max_queries < 1:
        raise ValueError("search_max_queries 必须 >= 1")
    if cfg.daily_new_faces < 0 or cfg.daily_familiar < 0 or cfg.daily_explore < 0:
        raise ValueError("daily 配额不能为负")
    if cfg.llm_max_retries < 0:
        raise ValueError("llm_max_retries 不能为负")
    if cfg.llm_timeout < 1:
        raise ValueError("llm_timeout 必须 >= 1")
    if cfg.explore_budget_default < 0:
        raise ValueError("explore_budget_default 不能为负")
    if cfg.flywheel_window_days < 1:
        raise ValueError("flywheel_window_days 必须 >= 1")
    if cfg.flywheel_promote_min_positive < 1:
        raise ValueError("flywheel_promote_min_positive 必须 >= 1")
    if cfg.flywheel_negative_eliminate < 1:
        raise ValueError("flywheel_negative_eliminate 必须 >= 1")
    if cfg.flywheel_idle_days < 1:
        raise ValueError("flywheel_idle_days 必须 >= 1")
    if cfg.flywheel_explore_budget_min < 0 or cfg.flywheel_explore_budget_max < 0:
        raise ValueError("探索预算上下限不能为负")
    if cfg.flywheel_explore_budget_min > cfg.flywheel_explore_budget_max:
        raise ValueError("flywheel_explore_budget_min 不能大于 max")
    if cfg.calibration_min_samples < 1:
        raise ValueError("calibration_min_samples 必须 >= 1")
    if cfg.calibration_fewshot_max < 0:
        raise ValueError("calibration_fewshot_max 不能为负")
    for name in ("scheduler_daily_time", "scheduler_weekly_time"):
        try:
            datetime.strptime(getattr(cfg, name), "%H:%M")
        except (TypeError, ValueError):
            raise ValueError(f"{name} 需要 HH:MM,得到 {getattr(cfg, name)!r}")
    if str(cfg.scheduler_weekly_day).lower() not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
        raise ValueError(f"scheduler_weekly_day 需要 mon..sun,得到 {cfg.scheduler_weekly_day!r}")
    if cfg.scheduler_poll_seconds < 1:
        raise ValueError("scheduler_poll_seconds 必须 >= 1")
    return cfg
