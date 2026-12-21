"""GitHub HTTP 请求层:限流识别、5xx 重试、GraphQL POST。纯标准库。"""
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

MAX_RETRIES = 2
RETRY_BACKOFF = 1.0


class GhError(Exception):
    """带限流/状态信息的 GitHub 请求错误。"""
    def __init__(self, message, status=None, remaining=None, reset=None, retry_after=None, body=""):
        super().__init__(message)
        self.status = status
        self.remaining = remaining
        self.reset = reset
        self.retry_after = retry_after
        self.body = body


def _headers(token, extra=None):
    h = {"Accept": "application/vnd.github+json", "User-Agent": "trend-agent-v5"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if extra:
        h.update(extra)
    return h


def _raise_for_http(e, url, retries, attempt, sleep, last_err):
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
        sleep(RETRY_BACKOFF * (2 ** attempt))
        return GhError(f"HTTP {e.code} {e.reason}: url={url}", status=e.code, body=body)
    raise GhError(f"GitHub 请求失败 HTTP {e.code} {e.reason}: url={url} body={body[:120]}",
                  status=e.code, remaining=rem, reset=reset, body=body)


def gh_request_json(req, retries=MAX_RETRIES, sleep=time.sleep, url=""):
    last_err = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            last_err = _raise_for_http(e, url or req.full_url, retries, attempt, sleep, last_err)
        except urllib.error.URLError as e:
            if attempt < retries:
                last_err = GhError(f"网络错误 {e.reason}: url={url or req.full_url}")
                sleep(RETRY_BACKOFF * (2 ** attempt))
                continue
            raise GhError(f"网络错误 {e.reason}: url={url or req.full_url}")
    raise last_err or GhError(f"请求失败: url={url}")


def gh_get(url, token, retries=MAX_RETRIES, sleep=time.sleep):
    req = urllib.request.Request(url, headers=_headers(token))
    return gh_request_json(req, retries=retries, sleep=sleep, url=url)


def gh_post(url, token, payload, retries=MAX_RETRIES, sleep=time.sleep):
    data = json.dumps(payload).encode("utf-8")
    headers = _headers(token, {"Content-Type": "application/json"})
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    return gh_request_json(req, retries=retries, sleep=sleep, url=url)


def gh_rate_limit(token):
    """GET /rate_limit 不消耗额度,用于真实运行前预检。"""
    return gh_get("https://api.github.com/rate_limit", token).get("resources", {})
