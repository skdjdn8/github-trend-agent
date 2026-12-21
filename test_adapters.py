"""外部数据源适配器测试:libraries.io 优先级 + GitHub dependents 抓取解析。"""
import unittest

import adapters


def _html_repositories(count="1,234"):
    return (f'<a class="btn-link" href="/o/r/network/dependents?dependent_type=REPOSITORY">'
            f'<svg>x</svg> {count} Repositories</a>')


def _html_used_by(count="42"):
    return (f'<div>Used by<span title="{count}" class="Counter">{count}</span></div>')


class AdaptersCase(unittest.TestCase):
    def test_priority_libraries_io_over_github_over_null(self):
        lib = adapters.get_dependents_adapter(env={"LIBRARIES_IO_API_KEY": "k", "GH_TOKEN": "t"})
        self.assertEqual(lib.name, "libraries.io")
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

    def test_github_adapter_unparseable_returns_missing(self):
        adapter = adapters.GitHubDependentsAdapter(token="t", html_fn=lambda url, token: "<html>nope</html>")
        res = adapter.fetch("owner/repo")
        self.assertFalse(res["available"])
        self.assertIsNone(res["dependents"])


if __name__ == "__main__":
    unittest.main()
