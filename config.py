"""集中配置:默认值、配置文件(JSON)与环境变量覆盖。纯标准库。"""
import json
import os
from dataclasses import dataclass, fields

# 保守默认值,均待真实数据校准(见 REPORT.md)
DEFAULT_ADOPTION_MIN_DEPENDENTS = 10
DEFAULT_ADOPTION_MIN_DOWNLOADS = 1000
DEFAULT_TOP_N = 40
DEFAULT_TIER2_N = 30
DEFAULT_WINDOW_DAYS = 90
DEFAULT_SEARCH_MAX_QUERIES = 10          # 未认证 Search 10/min
AUTH_SEARCH_MAX_QUERIES = 30


@dataclass
class AgentConfig:
    top_n: int = DEFAULT_TOP_N
    tier2_n: int = DEFAULT_TIER2_N
    window_days: int = DEFAULT_WINDOW_DAYS
    skip_tier2: bool = False
    offline: bool = False
    adoption_min_dependents: int = DEFAULT_ADOPTION_MIN_DEPENDENTS
    adoption_min_downloads: int = DEFAULT_ADOPTION_MIN_DOWNLOADS
    search_max_queries: int = DEFAULT_SEARCH_MAX_QUERIES
    tier2_budget_calls: int = 0             # 0 表示不额外限制(仅由上层额度控制)
    db_path: str = ""


_ENV_INT = {
    "ADOPTION_MIN_DEPENDENTS": "adoption_min_dependents",
    "ADOPTION_MIN_DOWNLOADS": "adoption_min_downloads",
    "TREND_AGENT_TOP_N": "top_n",
    "TREND_AGENT_TIER2_N": "tier2_n",
    "TREND_AGENT_WINDOW_DAYS": "window_days",
    "TREND_AGENT_SEARCH_MAX_QUERIES": "search_max_queries",
}


def _coerce_int(name, value):
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"配置项 {name} 需要整数,得到 {value!r}")
    return v


def load_config(config_path=None, env=None):
    """读取 JSON 配置文件(可选)+ 环境变量覆盖;CLI 参数由调用方再覆盖。"""
    env = os.environ if env is None else env
    cfg = AgentConfig()
    if config_path:
        with open(config_path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置文件必须是 JSON 对象")
        valid = {f.name for f in fields(AgentConfig)}
        for k, v in data.items():
            if k not in valid:
                raise ValueError(f"未知配置项: {k}")
            if isinstance(getattr(cfg, k), bool):
                setattr(cfg, k, bool(v))
            elif isinstance(getattr(cfg, k), int):
                setattr(cfg, k, _coerce_int(k, v))
            else:
                setattr(cfg, k, v)
    for env_key, attr in _ENV_INT.items():
        if env.get(env_key):
            setattr(cfg, attr, _coerce_int(env_key, env[env_key]))
    if cfg.top_n < 0:
        raise ValueError("top_n 不能为负")
    if cfg.tier2_n < 0:
        raise ValueError("tier2_n 不能为负")
    if cfg.window_days < 1:
        raise ValueError("window_days 必须 >= 1")
    if cfg.adoption_min_dependents < 0 or cfg.adoption_min_downloads < 0:
        raise ValueError("adoption 门槛不能为负")
    if cfg.search_max_queries < 1:
        raise ValueError("search_max_queries 必须 >= 1")
    return cfg
