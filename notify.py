"""通知渠道:把日报/周报摘要推给用户(微信 Server酱/PushPlus 等),可插拔。

设计同 adapters.py:统一 send(title, content) 接口,渠道按环境变量选择,
凭证只从环境变量读、不写文件、不打印到日志。未配置任何渠道时用 NullNotifier(不发)。

环境变量:
  NOTIFY_CHANNEL        serverchan | pushplus | (空=不发)
  SERVERCHAN_SEND_KEY   Server酱的 SendKey
  PUSHPLUS_TOKEN        PushPlus 的 token
"""
import json
import os
import urllib.parse
import urllib.request


class Notifier:
    name = "base"

    def available(self) -> bool:
        return False

    def send(self, title: str, content: str) -> dict:
        raise NotImplementedError


class NullNotifier(Notifier):
    name = "null"

    def send(self, title, content):
        return {"ok": False, "channel": self.name, "skipped": True,
                "reason": "未配置通知渠道(设置 NOTIFY_CHANNEL 与对应凭证)"}


def _post(url, payload, content_type, urlopen_fn, timeout):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type})
    with urlopen_fn(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


class ServerChanNotifier(Notifier):
    """Server酱(ServerChan):推到微信,免费。https://sct.ftqq.com 注册拿 SendKey。"""

    name = "serverchan"

    def __init__(self, send_key, urlopen_fn=None, timeout=15):
        self._send_key = send_key
        self._urlopen = urlopen_fn or urllib.request.urlopen
        self._timeout = timeout

    def available(self):
        return bool(self._send_key)

    def send(self, title, content):
        url = f"https://sctapi.ftqq.com/{self._send_key}.send"
        body = _post(url, {"title": title, "desp": content},
                     "application/json", self._urlopen, self._timeout)
        code = body.get("code")
        return {"ok": code == 0, "channel": self.name, "response_code": code,
                "message": body.get("message") or body.get("info")}


class PushPlusNotifier(Notifier):
    """PushPlus:推到微信,免费。https://www.pushplus.plus 注册拿 token。"""

    name = "pushplus"

    def __init__(self, token, urlopen_fn=None, timeout=15):
        self._token = token
        self._urlopen = urlopen_fn or urllib.request.urlopen
        self._timeout = timeout

    def available(self):
        return bool(self._token)

    def send(self, title, content):
        body = _post("https://www.pushplus.plus/send",
                     {"token": self._token, "title": title, "content": content,
                      "template": "markdown"},
                     "application/json", self._urlopen, self._timeout)
        code = body.get("code")
        return {"ok": code == 200, "channel": self.name, "response_code": code,
                "message": body.get("msg")}


def get_notifier(env=None):
    """按环境变量选择通知渠道;未配置返回 NullNotifier。"""
    env = os.environ if env is None else env
    channel = (env.get("NOTIFY_CHANNEL") or "").strip().lower()
    if channel == "serverchan":
        return ServerChanNotifier(env.get("SERVERCHAN_SEND_KEY", ""))
    if channel == "pushplus":
        return PushPlusNotifier(env.get("PUSHPLUS_TOKEN", ""))
    return NullNotifier()


# ---------------- 摘要生成 ----------------

def _repo_link(full_name: str) -> str:
    return f"[{full_name}](https://github.com/{full_name})"


def build_daily_digest(report: dict) -> tuple[str, str]:
    """从 daily report 生成推送摘要 (title, markdown_content)。"""
    date = report.get("date", "")
    columns = report.get("columns") or {}
    familiar = columns.get("familiar") or []
    new_faces = columns.get("new_faces") or []
    stats = report.get("stats") or {}

    lines = []
    insight = report.get("insight")
    if insight:
        lines.append(f"🤖 {insight}")
        lines.append("")
    if familiar:
        lines.append("## ✅ 值得关注")
        for r in familiar:
            lang = r.get("lang") or ""
            verdict = r.get("llm_verdict") or ""
            desc = r.get("description") or ""
            tag = f" · {verdict}" if verdict else ""
            line = f"- {_repo_link(r['full_name'])} · {lang}{tag}"
            if desc:
                line += f"：{desc}"
            lines.append(line)
    if new_faces:
        lines.append("## 🔥 新热点")
        for r in new_faces:
            lang = r.get("lang") or ""
            lines.append(f"- {_repo_link(r['full_name'])} · {lang}")

    footer = (f"新热点 {stats.get('unknown', 0)} · 值得关注 {stats.get('pass', 0)}"
              f" · 观察中 {stats.get('fail', 0)}")
    title = f"GitHub 趋势日报 {date}"
    return title, "\n".join(lines + ["", footer])


def build_weekly_digest(report: dict) -> tuple[str, str]:
    """从 weekly report 生成推送摘要 (title, markdown_content)。"""
    week = report.get("week", "")
    top10 = report.get("top10") or []
    lines = ["## 本周 Top10（按热度）"]
    for e in top10:
        lang = e.get("lang") or ""
        desc = e.get("description") or ""
        line = f"{e.get('rank', '-')}. {_repo_link(e['full_name'])} · {lang}"
        if desc:
            line += f"：{desc}"
        lines.append(line)
    title = f"GitHub 趋势周报 {week}"
    return title, "\n".join(lines)
