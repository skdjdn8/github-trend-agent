"""外部数据源适配器测试:GitHub dependents 抓取解析与优先级。"""
import os
import unittest
from unittest import mock

import adapters


def _html_repositories(count="1,234"):
    return (f'<a class="btn-link" href="/o/r/network/dependents?dependent_type=REPOSITORY">'
            f'<svg>x</svg> {count} Repositories</a>')


def _html_used_by(count="42"):
    return (f'<div>Used by<span title="{count}" class="Counter">{count}</span></div>')


class AdaptersCase(unittest.TestCase):
    def test_priority_github_html_over_null(self):
        gh = adapters.get_dependents_adapter(env={"GH_TOKEN": "t"})
        self.assertEqual(gh.name, "github_html")
        self.assertTrue(gh.configured())
        null = adapters.get_dependents_adapter(env={})
        self.assertEqual(null.name, "unavailable")

    def test_github_adapter_parses_repositories_counter(self):
        adapter = adapters.GitHubDependentsAdapter(
            token="t", html_fn=lambda url, token: _html_repositories())
        res = adapter.fetch("owner/repo")
        self.assertTrue(res["available"])
        self.assertEqual(res["dependents"], 1234)
        self.assertEqual(res["source"], "github_html")

    def test_github_adapter_parses_used_by_fallback(self):
        adapter = adapters.GitHubDependentsAdapter(
            token="t", html_fn=lambda url, token: _html_used_by("3,007"))
        self.assertEqual(adapter.fetch("owner/repo")["dependents"], 3007)

    def test_github_adapter_missing_token_unavailable(self):
        adapter = adapters.GitHubDependentsAdapter(token=None)
        res = adapter.fetch("owner/repo")
        self.assertFalse(res["available"])
        self.assertIsNone(res["dependents"])

    def test_explicit_none_token_ignores_ambient_env(self):
        # 环境里有 GH_TOKEN 时,显式 token=None 仍应表示「无 token」,不发起真实请求
        calls = []
        with mock.patch.dict(os.environ, {"GH_TOKEN": "ambient"}, clear=False):
            adapter = adapters.GitHubDependentsAdapter(
                token=None, html_fn=lambda url, token: calls.append(url))
            res = adapter.fetch("owner/repo")
        self.assertFalse(adapter.configured())
        self.assertFalse(res["available"])
        self.assertEqual(calls, [])

    def test_github_adapter_unparseable_returns_missing(self):
        adapter = adapters.GitHubDependentsAdapter(token="t", html_fn=lambda url, token: "<html>nope</html>")
        res = adapter.fetch("owner/repo")
        self.assertFalse(res["available"])
        self.assertIsNone(res["dependents"])


if __name__ == "__main__":
    unittest.main()
