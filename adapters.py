"""可插拔外部数据源适配器(生产采用 dependents 数据源)。

- DependentsAdapter:统一 fetch(full_name) 接口,返回 {dependents, source, available, error}。
- GitHubDependentsAdapter(github_html):抓 GitHub network/dependents 页的 "Repositories/Used by"
  计数,有 GH_TOKEN 时启用;解析失败返回缺失,不伪造 0。GitHub 无公开 REST 给出 dependents
  数量,故为近似值。
- 历史:libraries.io 适配器已于 2025 年移除 —— 该服务被 Sonar/Tidelift 收购后关停,
  无法再注册或获取新 API key(主页/文档/注册页均重定向或 403)。替代方向(deps.dev /
  ecosyste.ms)按「包名」而非 GitHub 仓库索引,需先做 repo → 包名 映射,留待后续接入。
- 密钥只从环境变量读取,不写入文件、不打印到日志/错误信息。
"""
import os
import re
import time
import urllib.parse
import urllib.request

ENV_GH_TOKEN = "GH_TOKEN"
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
            "error": "未配置依赖方数据源(设置 GH_TOKEN 启用 github_html 近似适配器)",
        }


def _fetch_dependents_html(url, token, retries=2):
    """抓 dependents 页;瞬时网络错误(SSL 握手超时等)指数退避重试,HTTP 4xx/5xx 不重试。"""
    last_err = None
    for attempt in range(retries + 1):
        headers = {"Accept": "text/html", "User-Agent": "trend-agent-v5"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
            return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError:
            raise  # 明确的 HTTP 错误(404 等)不重试
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
                continue
    raise last_err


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


_UNSET = object()


class GitHubDependentsAdapter(DependentsAdapter):
    """GitHub dependents 页抓取(approximate;有 GH_TOKEN 时启用)。

    GitHub 没有公开 REST 端点给出 dependents 数量,这里抓 network/dependents 页的
    "Repositories" 计数;解析失败返回缺失,不伪造 0。
    """

    name = "github_html"

    def __init__(self, token=_UNSET, html_fn=None, env=None):
        env = os.environ if env is None else env
        # 显式传 token=None 表示「明确不要 token」;只有不传(哨兵)才回退读 env,
        # 否则无法在已设置 GH_TOKEN 的环境里构造「无 token」适配器(测试会偷偷联网)。
        self._token = env.get(ENV_GH_TOKEN) if token is _UNSET else token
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


def get_dependents_adapter(env=None, html_fn=None):
    """按环境变量选择适配器:github_html(GH_TOKEN)> null。

    libraries.io 已于 2025 年移除(服务关停,见模块 docstring)。
    """
    env = os.environ if env is None else env
    if env.get(ENV_GH_TOKEN):
        return GitHubDependentsAdapter(html_fn=html_fn, env=env)
    return NullDependentsAdapter()
