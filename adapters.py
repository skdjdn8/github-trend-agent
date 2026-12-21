"""可插拔外部数据源适配器。

- DependentsAdapter:生产采用(dependents)数据源;默认未配置,仅当环境变量
  LIBRARIES_IO_API_KEY 存在时才启用 libraries.io。
- 密钥只从环境变量读取,不写入文件、不打印到日志/错误信息。
"""
import json
import os
import re
import urllib.parse
import urllib.request

ENV_LIBRARIES_IO_KEY = "LIBRARIES_IO_API_KEY"
ENV_GH_TOKEN = "GH_TOKEN"
LIBRARIES_IO_BASE = "https://libraries.io/api"
GITHUB_DEPENDENTS_URL = "https://github.com/{owner}/{name}/network/dependents"


class DependentsAdapter:
    name = "base"

    def configured(self):
        return False

    def fetch(self, full_name):
        raise NotImplementedError


class NullDependentsAdapter(DependentsAdapter):
    name = "unavailable"

    def fetch(self, full_name):
        return {
            "dependents": None,
            "source": "unavailable",
            "available": False,
            "error": "未配置依赖方数据源(设置 LIBRARIES_IO_API_KEY 启用 libraries.io)",
        }


def _default_http_get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                               "User-Agent": "trend-agent-v5"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def _parse_dependents_payload(payload):
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        for key in ("total", "dependents", "count"):
            v = payload.get(key)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        results = payload.get("results")
        if isinstance(results, list):
            return len(results)
    return None


class LibrariesIoAdapter(DependentsAdapter):
    """libraries.io dependents 适配器(默认关闭,需环境变量 key)。"""
    name = "libraries.io"

    def __init__(self, api_key=None, get_fn=None, base_url=LIBRARIES_IO_BASE, env=None):
        env = os.environ if env is None else env
        self._api_key = api_key if api_key is not None else env.get(ENV_LIBRARIES_IO_KEY)
        self._get = get_fn or _default_http_get
        self._base_url = base_url

    def configured(self):
        return bool(self._api_key)

    def fetch(self, full_name):
        if not self.configured():
            return {
                "dependents": None, "source": "libraries.io", "available": False,
                "error": "libraries.io 未配置(缺少环境变量 LIBRARIES_IO_API_KEY)",
            }
        if not isinstance(full_name, str) or "/" not in full_name:
            return {"dependents": None, "source": "libraries.io", "available": False,
                    "error": f"非法 repo: {full_name!r}"}
        owner, name = full_name.split("/", 1)
        qs = urllib.parse.urlencode({"api_key": self._api_key, "per_page": 100})
        url = f"{self._base_url}/github/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}/dependents?{qs}"
        try:
            payload = self._get(url)
        except Exception as e:
            # 不把含 api_key 的 URL 带进错误信息
            code = getattr(e, "code", None)
            msg = f"libraries.io 请求失败 HTTP {code}" if code else "libraries.io 请求失败"
            return {"dependents": None, "source": "libraries.io", "available": False, "error": msg}
        count = _parse_dependents_payload(payload)
        if count is None:
            return {"dependents": None, "source": "libraries.io", "available": False,
                    "error": "libraries.io 响应无法解析 dependents 数量"}
        return {"dependents": count, "source": "libraries.io", "available": True, "error": None}


def _fetch_dependents_html(url, token):
    headers = {"Accept": "text/html", "User-Agent": "trend-agent-v5"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
    return raw.decode("utf-8", "replace")


def _parse_github_dependents(html):
    """从 GitHub network/dependents 页解析 "Repositories/Used by" 计数(approximate)。"""
    if not isinstance(html, str) or not html:
        return None
    # 1) dependents 页 "N Repositories" 计数(dependent_type=REPOSITORY 锚点附近)
    m = re.search(r'dependent_type=REPOSITORY[^>]*>([\s\S]{0,500}?)([\d][\d,]*)\s+Repositories', html)
    if m:
        try:
            return int(m.group(2).replace(",", ""))
        except ValueError:
            pass
    # 2) "Used by" 计数
    m = re.search(r'Used by\s*<span[^>]*title="([0-9][0-9,]*)"', html, re.S)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            pass
    # 3) 兜底:任意 "N Repositories"
    m = re.search(r'([\d][\d,]*)\s+Repositories', html)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            pass
    return None


class GitHubDependentsAdapter(DependentsAdapter):
    """GitHub dependents 页抓取(approximate;有 GH_TOKEN 时启用)。

    GitHub 没有公开 REST 端点给出 dependents 数量,这里抓 network/dependents 页的
    "Repositories" 计数;解析失败返回缺失,不伪造 0。真实权威计数仍建议 libraries.io。
    """

    name = "github_html"

    def __init__(self, token=None, html_fn=None, env=None):
        env = os.environ if env is None else env
        self._token = token if token is not None else env.get(ENV_GH_TOKEN)
        self._html_fn = html_fn or _fetch_dependents_html

    def configured(self):
        return bool(self._token)

    def fetch(self, full_name):
        if not self.configured():
            return {"dependents": None, "source": self.name, "available": False,
                    "error": "未配置 GH_TOKEN,无法抓取 GitHub dependents 页"}
        if not isinstance(full_name, str) or "/" not in full_name:
            return {"dependents": None, "source": self.name, "available": False,
                    "error": f"非法 repo: {full_name!r}"}
        owner, name = full_name.split("/", 1)
        url = GITHUB_DEPENDENTS_URL.format(
            owner=urllib.parse.quote(owner), name=urllib.parse.quote(name))
        try:
            html = self._html_fn(url, self._token)
        except Exception as e:
            code = getattr(e, "code", None)
            msg = f"github dependents 抓取失败 HTTP {code}" if code else "github dependents 抓取失败"
            return {"dependents": None, "source": self.name, "available": False, "error": msg}
        count = _parse_github_dependents(html)
        if count is None:
            return {"dependents": None, "source": self.name, "available": False,
                    "error": "无法从 GitHub dependents 页解析数量"}
        return {"dependents": count, "source": self.name, "available": True, "error": None}


def get_dependents_adapter(env=None, get_fn=None, html_fn=None):
    """按环境变量选择适配器;优先级 libraries.io > github_html(GH_TOKEN)> null。"""
    env = os.environ if env is None else env
    if env.get(ENV_LIBRARIES_IO_KEY):
        return LibrariesIoAdapter(get_fn=get_fn, env=env)
    if env.get(ENV_GH_TOKEN):
        return GitHubDependentsAdapter(html_fn=html_fn, env=env)
    return NullDependentsAdapter()
