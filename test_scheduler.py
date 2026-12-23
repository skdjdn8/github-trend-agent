"""M3 调度离线测试:假时钟 + 临时 DB,不真实等待、不联网。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from unittest import mock

import config
import main
import scheduler
import storage
import weekly

DATE = "2026-12-21"          # 周一(2026-W52)
SUNDAY = "2026-12-27"


def tier2_for(name):
    return {
        "unique_contributors": 8, "commits_30d": 20, "issues_total": 5,
        "issue_close_rate": 0.6, "issue_response_hours": 12.0, "release_count": 2,
        "downloads": 500, "dependents": 12, "dependents_source": "fixture",
        "readme_chars": 100, "readme_excerpt": f"# {name}\nfixture readme",
        "readme_sha": f"rsha-{name}", "latest_commit_sha": f"csha-{name}",
        "missing": [], "errors": {},
    }


def seed_day(conn, date, names=None):
    specs = names or [("go/a", "Go", "pass", 0.7), ("new/b", "Zig", "unknown", 0.8),
                      ("php/c", "PHP", "fail", 0.2)]
    for name, lang, gate, trend in specs:
        rid = storage.upsert_repo(conn, {
            "full_name": name, "lang": lang, "lang_bucket": __import__("buckets").lang_bucket(lang),
            "age_bucket": "0-30d", "stars": 100, "forks": 2,
            "gate_result": gate, "trend_score": trend,
        })
        storage.write_snapshot(conn, rid, date, stars=100, forks=2,
                               tier2=tier2_for(name), meta={"topics": ["fixture"]})
        storage.write_score(conn, rid, date, {
            "v30": 10.0, "v7": 8.0, "a": 0.8, "pulse": 0.2, "growth": 0.5,
            "adoption_growth": 0.4, "community": 0.3, "pulse_penalty": 1.0,
            "trend_score": trend, "is_proxy": 0, "detail": {"missing": []},
        })


class SchedulerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "sched.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        self.log_path = os.path.join(self._tmp.name, "scheduler.log")
        self.cfg = config.AgentConfig(report_dir=self.report_dir, scheduler_log_path=self.log_path)
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def _run_cli(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_due_detection_daily_and_weekly(self):
        now_early = datetime(2026, 12, 21, 8, 30)
        now_due = datetime(2026, 12, 21, 9, 5)
        due, reason = scheduler.daily_due(self.conn, now_early, self.cfg)
        self.assertFalse(due)
        self.assertIn("before_time", reason)
        due, reason = scheduler.daily_due(self.conn, now_due, self.cfg)
        self.assertTrue(due)
        self.assertEqual(reason, "due")
        # 周一:weekly(周日 10:00)不到期
        due_w, reason_w = scheduler.weekly_due(self.conn, now_due, self.cfg)
        self.assertFalse(due_w)
        self.assertIn("not_weekday", reason_w)
        # 周日 09:30 未到 10:00;10:05 到期
        self.assertFalse(scheduler.weekly_due(self.conn, datetime(2026, 12, 27, 9, 30), self.cfg)[0])
        due_w, _ = scheduler.weekly_due(self.conn, datetime(2026, 12, 27, 10, 5), self.cfg)
        self.assertTrue(due_w)
        # 自定义星期/时间
        cfg2 = config.AgentConfig(scheduler_weekly_day="mon", scheduler_weekly_time="08:00")
        self.assertTrue(scheduler.weekly_due(self.conn, datetime(2026, 12, 21, 8, 30), cfg2)[0])
        self.assertFalse(scheduler.weekly_due(self.conn, datetime(2026, 12, 22, 8, 30), cfg2)[0])
        # 记录 state 后同日不再 due
        storage.set_profile(self.conn, scheduler.STATE_DAILY_KEY, {"date": DATE})
        due2, reason2 = scheduler.daily_due(self.conn, now_due, self.cfg)
        self.assertFalse(due2)
        self.assertIn("already_ran", reason2)
        storage.set_profile(self.conn, scheduler.STATE_WEEKLY_KEY, {"week": weekly.week_key(DATE)})
        self.assertIn("already_ran",
                      scheduler.weekly_due(self.conn, datetime(2026, 12, 27, 10, 5), self.cfg)[1])

    def test_run_due_no_token_graceful_degrade_and_dedup(self):
        seed_day(self.conn, DATE)
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        by_task = {r["task"]: r for r in res["results"]}
        self.assertEqual(by_task["daily"]["status"], "degraded_no_token")
        self.assertIn("不伪造", by_task["daily"]["detail"]["reason"])
        self.assertEqual(by_task["daily"]["detail"]["llm_status"], "unavailable")
        self.assertEqual(by_task["flywheel"]["status"], "ok")
        self.assertEqual(by_task["weekly"]["status"], "skipped")
        # 记录了 runs 与 state、日志
        runs = self.conn.execute("SELECT mode, status FROM runs ORDER BY id").fetchall()
        self.assertEqual([(r["mode"], r["status"]) for r in runs],
                         [("scheduler:daily", "degraded_no_token"),
                          ("scheduler:flywheel", "ok")])
        self.assertEqual(scheduler.daily_state(self.conn)["date"], DATE)
        self.assertTrue(os.path.exists(self.log_path))
        with open(self.log_path, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("task=daily status=degraded_no_token", log)
        self.assertIn("task=flywheel status=ok", log)
        # 当日重复运行:防重跳过,不再新增 runs
        with mock.patch.dict(os.environ, env, clear=True):
            res2 = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 10, 0),
                                     cfg=self.cfg, log_path=self.log_path)
        by2 = {r["task"]: r for r in res2["results"]}
        self.assertEqual(by2["daily"]["status"], "skipped")
        self.assertIn("already_ran", by2["daily"]["reason"])
        self.assertEqual(by2["weekly"]["status"], "skipped")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 2)

    def test_no_token_and_no_data_does_not_fabricate_daily(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        by_task = {r["task"]: r for r in res["results"]}
        self.assertEqual(by_task["daily"]["status"], "degraded_no_token_no_data")
        self.assertEqual(storage.get_daily_report(self.conn, DATE), None)
        # 未伪造 scores/daily_reports
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM daily_reports").fetchone()[0], 0)

    def test_sunday_weekly_task_runs_flywheel_and_calibrate(self):
        seed_day(self.conn, DATE)       # 周内有数据(2026-W52)
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 27, 10, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        by_task = {r["task"]: r for r in res["results"]}
        # 周日 10:05: daily 也 due(当日无 scores → degraded_no_token_no_data)
        self.assertEqual(by_task["daily"]["status"], "degraded_no_token_no_data")
        fw_results = [r for r in res["results"] if r["task"] == "flywheel"]
        self.assertEqual(fw_results[0]["status"], "ok")           # 每日任务触发的飞轮
        self.assertEqual(fw_results[1]["status"], "skipped")      # 每周任务同批不重复跑
        self.assertEqual(fw_results[1]["reason"], "already_ran_in_batch")
        self.assertEqual(by_task["weekly"]["status"], "ok")
        self.assertEqual(by_task["calibrate"]["status"], "pending")
        self.assertEqual(by_task["calibrate"]["detail"]["sample_count"], 0)
        self.assertEqual(scheduler.weekly_state(self.conn)["week"], weekly.week_key(SUNDAY))
        modes = [r["mode"] for r in self.conn.execute("SELECT mode FROM runs ORDER BY id")]
        self.assertIn("scheduler:weekly", modes)
        self.assertIn("scheduler:calibrate", modes)
        # 周报文件已写
        wk = weekly.week_key(SUNDAY)
        self.assertTrue(os.path.exists(os.path.join(self.report_dir, f"weekly-{wk}.md")))
        # 同日 11:00 再跑:全部跳过
        with mock.patch.dict(os.environ, env, clear=True):
            res2 = scheduler.run_due(self.db, now=datetime(2026, 12, 27, 11, 0),
                                     cfg=self.cfg, log_path=self.log_path)
        by2 = {r["task"]: r for r in res2["results"]}
        self.assertEqual(by2["daily"]["status"], "skipped")
        self.assertEqual(by2["weekly"]["status"], "skipped")

    def test_token_path_calls_real_pipeline_via_mock(self):
        env = dict(os.environ)
        env["GH_TOKEN"] = "fake-token-for-offline-test"
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(main, "_run_real", return_value=0) as m:
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        self.assertEqual(m.call_count, 1)
        by_task = {r["task"]: r for r in res["results"]}
        self.assertEqual(by_task["daily"]["status"], "ok")
        self.assertTrue(by_task["daily"]["detail"]["token"])

    def test_token_path_generates_daily_from_scan_scores(self):
        def fake_run_real(cfg, now):
            # 真实抓取由网络完成;这里只模拟它落库后的 scores/gate。
            seed_day(self.conn, DATE)
            return 0

        env = dict(os.environ)
        env["GH_TOKEN"] = "fake-token-for-offline-test"
        env.pop("LLM_API_KEY", None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(main, "_run_real", side_effect=fake_run_real) as m:
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        self.assertEqual(m.call_count, 1)
        by_task = {r["task"]: r for r in res["results"]}
        detail = by_task["daily"]["detail"]
        self.assertEqual(by_task["daily"]["status"], "ok")
        self.assertTrue(detail["token"])
        self.assertIn("stats", detail)
        self.assertEqual(detail["llm_status"], "unavailable")
        # 调度真实分支不能只扫描;必须留下可复用的 v5 daily。
        self.assertIsNotNone(storage.get_daily_report(self.conn, DATE))

    def test_offline_mode_uses_explicit_offline_runner(self):
        calls = []

        def fake_runner(cfg, now, seed_data=None):
            calls.append((cfg.offline, now.strftime("%Y-%m-%d"), len(seed_data)))
            return 0

        cfg = config.AgentConfig(report_dir=self.report_dir, scheduler_log_path=self.log_path,
                                 offline=True)
        res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5), cfg=cfg,
                                log_path=self.log_path, offline_runner=fake_runner)
        by_task = {r["task"]: r for r in res["results"]}
        self.assertEqual(by_task["daily"]["status"], "ok_offline_fixture")
        self.assertTrue(by_task["daily"]["detail"]["offline_fixture"])
        self.assertEqual(by_task["daily"]["detail"]["llm"], "mock")
        self.assertEqual(calls, [(True, DATE, 7)])
        # :memory: 不支持 offline 调度,如实记录降级
        res_mem = scheduler.run_due(":memory:", now=datetime(2026, 12, 21, 9, 5), cfg=cfg,
                                    log_path=self.log_path, offline_runner=fake_runner)
        by_mem = {r["task"]: r for r in res_mem["results"]}
        self.assertEqual(by_mem["daily"]["status"], "degraded_offline_memory_db")

    def test_run_now_tasks_subset_and_loop_one_iteration(self):
        seed_day(self.conn, DATE)
        res = scheduler.run_now(self.db, now=datetime(2026, 12, 21, 7, 0), cfg=self.cfg,
                                tasks=["flywheel", "calibrate"], log_path=self.log_path)
        self.assertEqual([r["task"] for r in res["results"]], ["flywheel", "calibrate"])
        self.assertEqual(res["results"][1]["status"], "pending")
        # run_now 忽略 due(07:00 早于 09:00 仍执行)
        # run_now 忽略 due(07:00 早于 09:00 仍执行);隔离 GH_TOKEN/LLM_API_KEY,避免触发真实 GitHub 扫描
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            res2 = scheduler.run_now(self.db, now=datetime(2026, 12, 21, 7, 0), cfg=self.cfg,
                                     tasks=["daily"], log_path=self.log_path)
        self.assertEqual(res2["results"][0]["task"], "daily")
        # loop 单次迭代(不真实等待)
        with mock.patch.dict(os.environ, env, clear=True):
            res3 = scheduler.loop(self.db, cfg=self.cfg, interval=9999,
                                  log_path=self.log_path, max_iterations=1,
                                  now_fn=lambda: datetime(2026, 12, 22, 9, 5))
        self.assertEqual(res3["mode"], "run_due")
        self.assertEqual(scheduler.daily_state(self.conn)["date"], "2026-12-22")

    def test_scheduler_cli_and_main_flags(self):
        seed_day(self.conn, DATE)
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            rc = scheduler.main(["--status", "--db", self.db, "--now", "2026-12-21T09:05:00",
                                 "--log-path", self.log_path])
        self.assertEqual(rc, 0)
        st = json.loads(out.getvalue())
        self.assertTrue(st["daily"]["due"])
        self.assertFalse(st["weekly"]["due"])
        # main 集成 flag:--scheduler-run-due(日志写到临时路径,避免污染工作区)
        cli_env = dict(env)
        cli_env["SCHEDULER_LOG_PATH"] = self.log_path
        with mock.patch.dict(os.environ, cli_env, clear=True):
            rc, text = self._run_cli(["--scheduler-run-due", "--db", self.db,
                                      "--scheduler-now", "2026-12-21T09:05:00",
                                      "--report-dir", self.report_dir])
            self.assertEqual(rc, 0)
            self.assertIn("调度(run_due)", text)
            self.assertIn("degraded_no_token", text)
            rc, text = self._run_cli(["--scheduler-status", "--db", self.db,
                                      "--scheduler-now", "2026-12-21T10:00:00"])
            self.assertEqual(rc, 0)
            st2 = json.loads(text)
            self.assertFalse(st2["daily"]["due"])
            self.assertIn("already_ran", st2["daily"]["reason"])
            # --scheduler-run-now 指定任务
            rc, text = self._run_cli(["--scheduler-run-now", "--scheduler-task", "calibrate",
                                      "--db", self.db, "--scheduler-now", "2026-12-21T10:00:00"])
            self.assertEqual(rc, 0)
            self.assertIn("calibrate: pending", text)
        # 非法时间
        rc = scheduler.main(["--status", "--db", self.db, "--now", "not-a-time"])
        self.assertEqual(rc, 2)

    def test_config_validation_scheduler(self):
        with self.assertRaises(ValueError):
            config.load_config(env={"SCHEDULER_DAILY_TIME": "25:99"})
        with self.assertRaises(ValueError):
            config.load_config(env={"SCHEDULER_WEEKLY_DAY": "funday"})
        cfg = config.load_config(env={"SCHEDULER_DAILY_TIME": "07:30",
                                      "SCHEDULER_WEEKLY_DAY": "sun"})
        self.assertEqual(cfg.scheduler_daily_time, "07:30")
        self.assertEqual(cfg.scheduler_weekly_day, "sun")

    def test_notify_failure_does_not_break_daily_task(self):
        """推送通道出错(超时/网络)不能拖垮日报任务本身。"""
        import notify
        seed_day(self.conn, DATE)

        class BoomNotifier(notify.Notifier):
            name = "boom"

            def available(self):
                return True

            def send(self, title, content):
                raise TimeoutError("push timeout")

        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(notify, "get_notifier", return_value=BoomNotifier()):
            res = scheduler.run_due(self.db, now=datetime(2026, 12, 21, 9, 5),
                                    cfg=self.cfg, log_path=self.log_path)
        by_task = {r["task"]: r for r in res["results"]}
        self.assertEqual(by_task["daily"]["status"], "degraded_no_token")
        self.assertIsNotNone(storage.get_daily_report(self.conn, DATE))
        with open(self.log_path, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("通知发送(channel=boom)", log)
        self.assertIn("TimeoutError", log)


if __name__ == "__main__":
    unittest.main()
