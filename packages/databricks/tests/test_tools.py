"""Every tool, called through the server and the real Databricks SDK, against an in-memory workspace."""

from datetime import UTC, datetime

from fake_databricks import USER, DatabricksTest

from lakeward_databricks import schemas

JOB = {
    "name": "nightly",
    "description": "v1",
    "schedule": {"quartz_cron_expression": "0 0 2 * * ?", "timezone_id": "UTC"},
    "parameters": [{"name": "day", "default": "today"}],
    "tasks": [
        {"task_key": "load", "notebook_task": {"notebook_path": "/load"}},
        {"task_key": "clean", "depends_on": [{"task_key": "load"}], "notebook_task": {"notebook_path": "/clean"}},
    ],
}
READS = {
    "list_workspaces",
    "whoami",
    "list_jobs",
    "get_job_definition",
    "list_job_runs",
    "get_run",
    "get_run_error",
}


def _shown(ms: int) -> str:
    return datetime.fromtimestamp(ms // 1000, UTC).isoformat()


class ToolsTest(DatabricksTest):
    def description(self, job_id: str) -> str:
        return self.fake.settings(job_id)["description"]

    def test_every_tool_is_covered(self):
        self.assertEqual({t.name for t in schemas.TOOLS}, READS)

    async def test_reads(self):
        job_id = self.fake.add_job(JOB)
        load = self.fake.task("load", output={"error": "no such table"})
        run_id = self.fake.add_run(job_id, "FAILED", [load])
        job = {
            "job_id": job_id,
            "name": "nightly",
            "creator": USER,
            "schedule": "0 0 2 * * ?",
            "paused": "UNPAUSED",
        }
        run = {
            "run_id": run_id,
            "job_id": job_id,
            "name": "nightly",
            "result": "FAILED",
            "message": None,
            "start": _shown(self.fake.runs[int(run_id)]["start_time"]),
            "end": _shown(self.fake.runs[int(run_id)]["end_time"]),
            "started_by": "PERIODIC",
            "url": f"{self.fake.url}/#job/{run_id}",
        }
        expected = {
            "list_workspaces": (
                {},
                {"workspaces": [{"workspace": "DEFAULT", "host": self.fake.host, "default": True}]},
            ),
            "whoami": ({}, {"user_name": USER, "display_name": "Some One"}),
            "list_jobs": ({}, {"jobs": [job]}),
            "get_job_definition": (
                {"job_id": job_id},
                {"job_id": job_id, "runs_as": USER, "creator": USER, "definition": self.fake.settings(job_id)},
            ),
            "list_job_runs": ({}, {"runs": [run]}),
            "get_run": ({"run_id": run_id}, {**run, "parameters": {}}),
            "get_run_error": ({"run_id": run_id}, run),
        }
        self.assertEqual(set(expected), READS)
        for tool, (arguments, part) in expected.items():
            with self.subTest(tool):
                answer = await self.call(tool, **arguments)
                self.assertPart(part, answer)
                if tool != "list_workspaces":
                    self.assertEqual(answer["workspace"], self.fake.host)
        self.assertEqual(self.fake.changes, [])

    async def test_the_job_list_is_paged_filtered_and_says_when_it_is_cut(self):
        ids = [self.fake.add_job({**JOB, "name": f"job {i}"}) for i in range(130)]
        listed = await self.call("list_jobs", limit=130)
        self.assertEqual((sorted(j["job_id"] for j in listed["jobs"]), "more" in listed), (sorted(ids), False))
        for limit in (100, 5):
            listed = await self.call("list_jobs", limit=limit)
            self.assertEqual((len(listed["jobs"]), "more" in listed), (limit, True))
        listed = await self.call("list_jobs", name="JOB 7")
        self.assertEqual([j["job_id"] for j in listed["jobs"]], [ids[7]])

    async def test_the_job_list_says_what_starts_each_job(self):
        base = {"tasks": JOB["tasks"]}
        file_arrival = {"file_arrival": {"url": "/Volumes/a/b/c/"}, "pause_status": "PAUSED"}
        for name, settings in (
            ("cron", {"schedule": JOB["schedule"]}),
            ("always", {"continuous": {"pause_status": "UNPAUSED"}}),
            ("files", {"trigger": file_arrival}),
            ("both", {"triggers": [{"schedule": JOB["schedule"]}, {**file_arrival, "overrides": {}}]}),
            ("by hand", {}),
        ):
            self.fake.add_job({**base, "name": name, **settings})
        jobs = {j["name"]: (j["schedule"], j["paused"]) for j in (await self.call("list_jobs"))["jobs"]}
        expected = {
            "cron": ("0 0 2 * * ?", "UNPAUSED"),
            "always": ("continuous", "UNPAUSED"),
            "files": ("file_arrival", "PAUSED"),
            "both": ("0 0 2 * * ?, file_arrival", "UNPAUSED"),
            "by hand": (None, None),
        }
        self.assertEqual(jobs, expected)

    async def test_a_refusal_does_not_show_paths_or_settings_of_this_computer(self):
        job_id = self.fake.add_job(JOB)
        self.fake.forbidden.add(int(job_id))
        failed, text = await self.ask("get_job_definition", job_id=job_id)
        self.assertTrue(failed)
        self.assertIn("does not have View", text)
        self.assertNotIn("config_file", text)
        self.assertNotIn("Config:", text)
