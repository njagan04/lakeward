"""Listing runs, repairing them, and finding the error that made one fail."""

import time

from fake_databricks import DatabricksTest


class RunListTest(DatabricksTest):
    async def test_filters(self):
        job, other = "11", "22"
        old = int(time.time() * 1000) - 48 * 3_600_000
        yesterday = self.fake.add_run(job, "FAILED", start_time=old)
        ok = self.fake.add_run(job, "SUCCESS")
        failed = self.fake.add_run(job, "FAILED")
        running = self.fake.add_run(job, "RUNNING")
        elsewhere = self.fake.add_run(other, "FAILED")
        for filters, expected in (
            ({}, [elsewhere, running, failed, ok]),
            ({"job_id": job}, [running, failed, ok]),
            ({"status": "FAILED"}, [elsewhere, failed]),
            ({"status": "RUNNING"}, [running]),
            ({"status": "SUCCESS", "job_id": other}, []),
            ({"job_id": job, "status": "FAILED", "hours": 72}, [failed, yesterday]),
            ({"status": "RUNNING", "hours": 24}, [running]),
        ):
            with self.subTest(filters):
                listed = await self.call("list_job_runs", **filters)
                self.assertEqual([r["run_id"] for r in listed["runs"]], expected)
                self.assertNotIn("more", listed)

    async def test_a_run_stuck_for_days_is_among_the_running_ones(self):
        long_ago = int(time.time() * 1000) - 72 * 3_600_000
        stuck = self.fake.add_run("11", "RUNNING", start_time=long_ago)
        listed = await self.call("list_job_runs", status="RUNNING")
        self.assertEqual([r["run_id"] for r in listed["runs"]], [stuck])

    async def test_a_long_list_is_paged_and_says_when_it_is_cut(self):
        ids = [self.fake.add_run("11", "FAILED" if i % 10 == 0 else "SUCCESS") for i in range(80)][::-1]
        for arguments, count, more in (
            ({"limit": 80}, 80, False),
            ({"limit": 79}, 79, True),
            ({"limit": 25}, 25, True),
            ({"limit": 8, "status": "FAILED"}, 8, False),
            ({"limit": 7, "status": "FAILED"}, 7, True),
        ):
            with self.subTest(arguments):
                listed = await self.call("list_job_runs", **arguments)
                self.assertEqual((len(listed["runs"]), "more" in listed), (count, more))
        self.assertEqual([r["run_id"] for r in (await self.call("list_job_runs"))["runs"]], ids)

    async def test_a_run_shows_the_last_attempt_of_each_task(self):
        first = self.fake.task("load", "FAILED")
        last = self.fake.task("load", "SUCCESS", attempt=1)
        parameters = [{"name": "day", "default": "today", "value": "monday"}, {"name": "env", "default": "dev"}]
        run_id = self.fake.add_run(None, "SUCCESS", [last, first], job_parameters=parameters)
        run = await self.call("get_run", run_id=run_id)
        self.assertEqual([(t["run_id"], t["result"]) for t in run["tasks"]], [(str(last["run_id"]), "SUCCESS")])
        self.assertEqual(run["parameters"], {"day": "monday", "env": "dev"})

    async def test_a_run_with_more_than_a_page_of_tasks(self):
        run_id = self.fake.add_run(None, "SUCCESS", [self.fake.task(f"t{i}", "SUCCESS") for i in range(230)])
        self.assertEqual(len((await self.call("get_run", run_id=run_id))["tasks"]), 230)

    async def test_a_missing_run_is_said_to_be_missing(self):
        for tool, more in (("get_run", {}),):
            self.assertEqual((await self.refused(tool, run_id="123", **more))["error"], "run_not_found")

    async def test_a_run_that_may_not_be_seen_is_not_missing(self):
        run_id = self.fake.add_run()
        self.fake.forbidden.add(int(run_id))
        refused, text = await self.ask("get_run", run_id=run_id)
        self.assertTrue(refused)
        self.assertIn("does not have View", text)
