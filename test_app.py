"""Web 服务层(API)契约测试:用 TestClient 走一遍全部端点(临时 DB,不联网)。

仅在 fastapi/httpx 已安装时运行;缺失则自动跳过(核心管线测试仍保持零依赖)。
"""
import io
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout

try:
    from fastapi.testclient import TestClient
    import app as app_module
    _HAS_WEB = True
except ImportError:  # fastapi / httpx 未安装
    _HAS_WEB = False


@unittest.skipUnless(_HAS_WEB, "fastapi/httpx 未安装,跳过 Web 层测试")
class WebAPICase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "web.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        os.environ["TREND_AGENT_DB"] = self.db
        os.environ["TREND_AGENT_REPORT_DIR"] = self.report_dir
        os.environ["ADMIN_API_KEY"] = "test-key"
        self.client = TestClient(app_module.app)

    def tearDown(self):
        self.client.close()
        os.environ.pop("TREND_AGENT_DB", None)
        os.environ.pop("TREND_AGENT_REPORT_DIR", None)
        os.environ.pop("ADMIN_API_KEY", None)
        self._tmp.cleanup()

    def _scan(self, mode="offline", timeout=30):
        """扫描现在是后台任务:POST 拿 job_id,轮询到 done/error 返回 job。"""
        with redirect_stdout(io.StringIO()):  # run_offline 会打印大量过程日志
            r = self.client.post(f"/api/scan?mode={mode}", headers={"X-Admin-Key": "test-key"})
            self.assertEqual(r.status_code, 202)
            job_id = r.json()["job_id"]
            deadline = time.time() + timeout
            job = None
            while time.time() < deadline:
                job = self.client.get(f"/api/scan/{job_id}",
                                      headers={"X-Admin-Key": "test-key"}).json()
                if job["status"] in ("done", "error"):
                    return job
                time.sleep(0.05)
        return job or {"status": "timeout"}

    def test_healthz(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("llm_status", body)
        self.assertIn("counts", body)

    def test_overview_empty(self):
        body = self.client.get("/api/overview").json()
        self.assertEqual(body["repos"], [])
        self.assertEqual(body["total_repos"], 0)

    def test_scan_seeds_data_then_daily_weekly_and_pagination(self):
        job = self._scan()
        self.assertEqual(job["status"], "done")
        self.assertGreaterEqual(len(job["result"]["daily_dates"]), 1)

        ov = self.client.get("/api/overview").json()
        self.assertGreater(ov["total_repos"], 0)
        self.assertEqual(len(ov["repos"]), ov["total_repos"])  # 默认返回全部

        page = self.client.get("/api/overview?limit=3&offset=0").json()
        self.assertEqual(len(page["repos"]), 3)
        self.assertEqual(page["total_repos"], ov["total_repos"])

        date = ov["daily_dates"][-1]
        d = self.client.get(f"/api/daily/{date}").json()
        self.assertIn("columns", d)
        self.assertIn("new_faces", d["columns"])

        week = ov["weekly_weeks"][-1]
        w = self.client.get(f"/api/weekly/{week}").json()
        self.assertIn("top10", w)

    def test_feedback_valid_and_invalid(self):
        self._scan()
        ok = self.client.post("/api/feedback", json={
            "full_name": "ollama/ollama", "signal": "up", "source": "test"},
            headers={"X-Admin-Key": "test-key"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["action"], "added")

        bad = self.client.post("/api/feedback", json={
            "full_name": "ollama/ollama", "signal": "hate"},
            headers={"X-Admin-Key": "test-key"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("非法信号", bad.json()["detail"])

    def test_write_endpoints_require_admin_key(self):
        # 无密钥头 → 401
        r = self.client.post("/api/feedback", json={"full_name": "a/b", "signal": "up"})
        self.assertEqual(r.status_code, 401)
        # 错误密钥 → 401
        r = self.client.post("/api/scan?mode=offline", headers={"X-Admin-Key": "wrong"})
        self.assertEqual(r.status_code, 401)

    def test_write_disabled_when_admin_key_missing(self):
        # 未配置 ADMIN_API_KEY → 写操作 503(失败关闭),不是放行
        saved = os.environ.pop("ADMIN_API_KEY", None)
        try:
            r = self.client.post("/api/scan?mode=offline")
            self.assertEqual(r.status_code, 503)
            self.assertIn("ADMIN_API_KEY", r.json()["detail"])
            r = self.client.post("/api/feedback", json={"full_name": "a/b", "signal": "up"})
            self.assertEqual(r.status_code, 503)
            # 健康检查如实报告未配置鉴权
            self.assertFalse(self.client.get("/healthz").json()["auth_configured"])
        finally:
            if saved is not None:
                os.environ["ADMIN_API_KEY"] = saved

    def test_placeholder_admin_key_is_rejected(self):
        # 忘了改 .env.example 的占位值 → 视为未配置,503
        os.environ["ADMIN_API_KEY"] = app_module.ADMIN_KEY_PLACEHOLDER
        try:
            r = self.client.post("/api/scan?mode=offline",
                                 headers={"X-Admin-Key": app_module.ADMIN_KEY_PLACEHOLDER})
            self.assertEqual(r.status_code, 503)
            self.assertIn("占位", r.json()["detail"])
        finally:
            os.environ["ADMIN_API_KEY"] = "test-key"

    def test_non_ascii_admin_key_returns_401_not_500(self):
        # compare_digest 对非 ASCII 字符串会抛 TypeError(→500);必须返回 401
        r = self.client.post("/api/scan?mode=offline", headers={b"X-Admin-Key": b"\xe9"})
        self.assertEqual(r.status_code, 401)

    def test_healthz_reports_auth_configured(self):
        self.assertTrue(self.client.get("/healthz").json()["auth_configured"])

    def test_logs_require_admin_key(self):
        # 日志接口会泄漏内部路径/状态,需管理密钥
        self.assertEqual(self.client.get("/api/logs").status_code, 401)
        r = self.client.get("/api/logs", headers={"X-Admin-Key": "test-key"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("lines", r.json())

    def test_scan_real_without_token_reports_error(self):
        token = os.environ.pop("GH_TOKEN", None)
        try:
            job = self._scan("real")
            self.assertEqual(job["status"], "error")
            self.assertIn("GH_TOKEN", job["error"])
        finally:
            if token is not None:
                os.environ["GH_TOKEN"] = token

    def test_scan_offline_mode_stays_offline(self):
        # 显式 mode=offline 时,即使环境有 GH_TOKEN 也走离线(不误触发真实网络)
        job = self._scan("offline")
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"]["mode"], "offline")

    def test_scan_poll_requires_admin_key(self):
        # GET /api/scan/{id} 也会返回内部日期/状态,需管理密钥
        self.assertEqual(self.client.get("/api/scan/someid").status_code, 401)

    def test_concurrent_scan_rejected(self):
        # 单飞闸门:已有扫描在跑时,再 POST 一个应返回 409
        with app_module._JOBS_LOCK:
            app_module._JOBS["fakerunning"] = {
                "job_id": "fakerunning", "status": "running", "phase": "x",
                "progress": 0, "started_at": "", "finished_at": None,
                "result": None, "error": None, "log": None,
            }
        try:
            r = self.client.post("/api/scan?mode=offline", headers={"X-Admin-Key": "test-key"})
            self.assertEqual(r.status_code, 409)
            self.assertIn("fakerunning", r.json()["detail"])
        finally:
            with app_module._JOBS_LOCK:
                app_module._JOBS.pop("fakerunning", None)

    def test_flywheel_and_profile(self):
        self._scan()
        fw = self.client.get("/api/flywheel").json()
        self.assertIn("counts", fw)
        prof = self.client.get("/api/profile").json()
        self.assertIn("present", prof)

    def test_unknown_route_404(self):
        r = self.client.get("/api/nope")
        self.assertEqual(r.status_code, 404)
        self.assertIn("detail", r.json())


if __name__ == "__main__":
    unittest.main()
