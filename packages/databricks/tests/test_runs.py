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
        for tool, more in (("get_run", {}), ("get_run_error", {}), ("repair_run", {"reason": "why"})):
            self.assertEqual((await self.refused(tool, run_id="123", **more))["error"], "run_not_found")

    async def test_a_run_that_may_not_be_seen_is_not_missing(self):
        run_id = self.fake.add_run()
        self.fake.forbidden.add(int(run_id))
        refused, text = await self.ask("get_run", run_id=run_id)
        self.assertTrue(refused)
        self.assertIn("does not have View", text)


class RepairTest(DatabricksTest):
    async def test_each_repair_names_the_one_before_it(self):
        run_id = self.fake.add_run("11", "FAILED", [self.fake.task("load"), self.fake.task("clean", "SUCCESS")])
        repairs = []
        for _ in range(3):
            repairs.append((await self.call("repair_run", run_id=run_id, reason="why"))["repair_id"])
            self.fake.runs[int(run_id)]["state"] = {"life_cycle_state": "TERMINATED", "result_state": "FAILED"}
            self.fake.runs[int(run_id)]["tasks"].append(self.fake.task("load", attempt=len(repairs)))
        sent = [body.get("latest_repair_id") for path, body in self.fake.changes if path == "jobs/runs/repair"]
        self.assertEqual(sent, [None, int(repairs[0]), int(repairs[1])])

    async def test_a_run_with_one_task_can_be_repaired(self):
        """Databricks' docs say it can't; a real workspace does it."""
        run_id = self.fake.add_run("11", "FAILED", [self.fake.task("load")])
        self.assertTrue((await self.call("repair_run", run_id=run_id, reason="why"))["started"])


class DiagnosisTest(DatabricksTest):
    async def errors(self, run_id: str) -> list[dict]:
        return (await self.call("get_run_error", run_id=run_id))["errors"]

    async def test_the_task_that_failed_and_not_the_ones_after_it(self):
        load = self.fake.task("load", output={"error": "no such table", "error_trace": "Trace", "logs": "log line"})
        tasks = [
            self.fake.task("setup", "SUCCESS"),
            self.fake.task("clean", "UPSTREAM_FAILED"),
            load,
            self.fake.task("publish", "UPSTREAM_FAILED"),
            self.fake.task("on_weekends", "EXCLUDED"),
        ]
        answer = await self.call("get_run_error", run_id=self.fake.add_run(None, "FAILED", tasks))
        self.assertEqual([e["task"] for e in answer["errors"]], ["load"])
        expected = {
            "run_id": str(load["run_id"]),
            "result": "FAILED",
            "code": "RUN_EXECUTION_ERROR",
            "error": "no such table",
            "error_trace": "Trace",
            "logs": "log line",
        }
        self.assertPart(expected, answer["errors"][0])
        self.assertEqual(answer["not_run_because_of_these"], ["clean", "publish"])

    async def test_after_a_repair_only_the_last_attempt_counts(self):
        tasks = [
            self.fake.task("load", output={"error": "first error"}),
            self.fake.task("clean", "UPSTREAM_FAILED"),
            self.fake.task("load", "SUCCESS", attempt=1),
            self.fake.task("clean", attempt=1, output={"error": "second error"}),
        ]
        errors = await self.errors(self.fake.add_run(None, "FAILED", tasks))
        self.assertEqual([(e["task"], e["error"]) for e in errors], [("clean", "second error")])

    async def test_a_run_that_succeeded_after_a_retry_did_not_fail(self):
        tasks = [self.fake.task("load"), self.fake.task("load", "SUCCESS", attempt=1)]
        answer = await self.call("get_run_error", run_id=self.fake.add_run(None, "SUCCESS", tasks))
        self.assertEqual(answer["errors"], [])
        self.assertIn("did not fail", answer["note"])

    async def test_a_run_that_succeeded_in_spite_of_a_failed_task(self):
        tasks = [self.fake.task("optional", output={"error": "oops"}), self.fake.task("load", "SUCCESS")]
        errors = await self.errors(self.fake.add_run(None, "SUCCESS_WITH_FAILURES", tasks))
        self.assertEqual([e["error"] for e in errors], ["oops"])

    async def test_a_failure_past_the_first_page_of_tasks(self):
        tasks = [self.fake.task(f"t{i}", "SUCCESS") for i in range(150)]
        tasks.append(self.fake.task("last", output={"error": "late"}))
        errors = await self.errors(self.fake.add_run(None, "FAILED", tasks))
        self.assertEqual([e["error"] for e in errors], ["late"])

    async def test_a_job_started_by_a_job_is_followed_to_its_error(self):
        broken = self.fake.task("transform", output={"error": "division by zero"})
        inner = self.fake.add_run(None, "FAILED", [broken, self.fake.task("after", "UPSTREAM_FAILED")])
        middle = self.fake.add_run(None, "FAILED", [self.fake.task("inner", child=inner)])
        outer = self.fake.add_run(None, "FAILED", [self.fake.task("middle", child=middle)])
        errors = await self.errors(outer)
        self.assertEqual(len(errors), 1)
        expected = {"task": "middle > inner > transform", "error": "division by zero"}
        self.assertPart({**expected, "run_id": str(broken["run_id"])}, errors[0])

    async def test_a_started_job_that_may_not_be_seen_does_not_hide_the_other_errors(self):
        child = self.fake.add_run(None, "FAILED", [self.fake.task("secret")])
        self.fake.forbidden.add(int(child))
        tasks = [self.fake.task("call", child=child), self.fake.task("load", output={"error": "no such table"})]
        errors = await self.errors(self.fake.add_run(None, "FAILED", tasks))
        self.assertEqual([e["task"] for e in errors], ["call", "load"])
        self.assertEqual(errors[1]["error"], "no such table")
        self.assertIn(child, errors[0]["note"])

    async def test_a_started_job_that_did_not_fail_is_not_blamed(self):
        child = self.fake.add_run(None, "SUCCESS", [self.fake.task("transform", "SUCCESS")])
        call = self.fake.task("call", "TIMEDOUT", message="Timed out waiting", child=child)
        (error,) = await self.errors(self.fake.add_run(None, "FAILED", [call]))
        self.assertPart({"task": "call", "result": "TIMEDOUT", "error": "Timed out waiting"}, error)

    async def test_the_failed_iterations_of_a_loop(self):
        """Also past the first page of iterations."""
        iterations = [self.fake.task("each_iteration", "SUCCESS") for _ in range(130)]
        for i in (3, 120):
            iterations[i] = self.fake.task("each_iteration", output={"error": f"input {i}"})
        loop = self.fake.task("each", iterations=iterations, message="2 iterations failed")
        errors = await self.errors(self.fake.add_run(None, "FAILED", [loop]))
        self.assertEqual([(e["task"], e["error"]) for e in errors], [("each", "input 3"), ("each", "input 120")])
        self.assertEqual([e["run_id"] for e in errors], [str(iterations[i]["run_id"]) for i in (3, 120)])

    async def test_a_loop_that_starts_jobs(self):
        child = self.fake.add_run(None, "FAILED", [self.fake.task("transform", output={"error": "bad input"})])
        loop = self.fake.task("each", iterations=[self.fake.task("each_iteration", child=child)])
        errors = await self.errors(self.fake.add_run(None, "FAILED", [loop]))
        self.assertEqual([(e["task"], e["error"]) for e in errors], [("each > transform", "bad input")])

    async def test_more_failures_than_are_shown_are_mentioned(self):
        answer = await self.call(
            "get_run_error", run_id=self.fake.add_run(None, "FAILED", [self.fake.task(f"t{i}") for i in range(12)])
        )
        self.assertEqual(len(answer["errors"]), 10)
        self.assertIn("12", answer["more"])

    async def test_more_failed_iterations_than_are_shown_are_mentioned(self):
        """Otherwise 10 of 12 bad inputs look like all of them."""
        loop = self.fake.task("each", iterations=[self.fake.task("each_iteration") for _ in range(12)])
        answer = await self.call("get_run_error", run_id=self.fake.add_run(None, "FAILED", [loop]))
        self.assertEqual(len(answer["errors"]), 10)
        self.assertIn("12 iterations", answer["more"])

    async def test_without_an_output_the_state_message_is_the_error(self):
        load = self.fake.task("load", message="The cluster could not start")
        self.fake.outputs.pop(load["run_id"])
        (error,) = await self.errors(self.fake.add_run(None, "FAILED", [load]))
        self.assertEqual(error["error"], "The cluster could not start")
        self.assertIn("output not available", error["note"])

    async def test_why_a_run_was_skipped(self):
        """As a real workspace answers: the output only says that it was skipped."""
        reason = "Skipped because only if/else condition tasks were run"
        task = self.fake.task("check", "SKIPPED", message=reason, output={"error": "Run was skipped"})
        (error,) = await self.errors(self.fake.add_run(None, "FAILED", [task]))
        self.assertEqual((error["error"], error["message"]), ("Run was skipped", reason))

    async def test_a_run_that_failed_before_any_task(self):
        run_id = self.fake.add_run(None, "FAILED")
        self.fake.runs[int(run_id)]["state"] = {
            "life_cycle_state": "INTERNAL_ERROR",
            "result_state": "FAILED",
            "state_message": "Quota reached",
        }
        self.assertEqual((await self.errors(run_id))[0]["error"], "Quota reached")

    async def test_colours_and_the_start_of_long_texts_are_left_out(self):
        long = "\x1b[0;31mfirst line\x1b[0m\n" + "x" * 50_000 + "\n\x1b[1;31mValueError\x1b[0m: the cause"
        output = {"error": "\x1b[31mValueError\x1b[0m: the cause", "error_trace": long, "logs": long}
        run_id = self.fake.add_run(None, "FAILED", [self.fake.task("load", output=output)])
        (error,) = await self.errors(run_id)
        self.assertEqual(error["error"], "ValueError: the cause")
        for key in ("error_trace", "logs"):
            self.assertTrue(error[key].endswith("\nValueError: the cause"), key)
            self.assertIn("cut", error[key][:20])
            self.assertLess(len(error[key]), 5000)
            self.assertNotIn("\x1b", error[key])

    async def test_the_last_failed_run_of_a_job(self):
        self.fake.add_run("11", "FAILED", [self.fake.task("load", output={"error": "older"})])
        wanted = self.fake.add_run("11", "FAILED", [self.fake.task("load", output={"error": "newer"})])
        for _ in range(30):  # more than one page
            self.fake.add_run("11", "SUCCESS")
        for result in ("CANCELED", "SKIPPED", "MAXIMUM_CONCURRENT_RUNS_REACHED", "RUNNING"):
            self.fake.add_run("11", result)
        self.fake.add_run("22", "FAILED", [self.fake.task("load", output={"error": "another job"})])
        answer = await self.call("get_run_error", job_id="11")
        self.assertEqual((answer["run_id"], answer["errors"][0]["error"]), (wanted, "newer"))

    async def test_a_job_without_a_failed_run(self):
        self.fake.add_run("11", "SUCCESS")
        self.fake.add_run("11", "CANCELED")
        answer = await self.call("get_run_error", job_id="11")
        self.assertEqual(answer["errors"], [])
        self.assertIn("note", answer)
        self.assertEqual((await self.refused("get_run_error"))["error"], "run_id_or_job_id_missing")
