"""Every tool, called through the server and the real Databricks SDK, against an in-memory workspace."""

import copy
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from fake_databricks import NEWER_SETTING, USER, DatabricksTest
from mcp.shared.memory import create_connected_server_and_client_session as connect

from lakeward_databricks import schemas
from lakeward_databricks.server import app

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
    "list_snapshots",
}
RUNS = {"run_job", "cancel_run", "repair_run"}
CHANGES = {"create_job", "update_job_definition", "delete_job"}
# Tested in test_clusters.py.
CLUSTER_READS = {"list_clusters", "get_cluster_definition", "get_cluster_events"}
CLUSTER_CHANGES = {"start_cluster", "restart_cluster", "terminate_cluster", "update_cluster_definition"}
MOVES = {"back_definition", "forward_definition", "rollback_definition"}


def _shown(ms: int) -> str:
    return datetime.fromtimestamp(ms // 1000, UTC).isoformat()


class ToolsTest(DatabricksTest):
    async def create(self, **changes) -> str:
        created = await self.call("create_job", definition={**copy.deepcopy(JOB), **changes}, reason="why")
        return created["job_id"]

    async def update(self, job_id: str, description: str, **more) -> dict:
        """What a client does: read the definition, edit it, send all of it back."""
        definition = (await self.call("get_job_definition", job_id=job_id))["definition"]
        definition = {**definition, "description": description, **more}
        arguments = {"definition": definition, "reason": "why", "change_summary": f"to {description}"}
        return await self.call("update_job_definition", job_id=job_id, **arguments)

    async def move(self, tool: str, job_id: str, **more) -> dict:
        return await self.call(tool, resource_type="job", id=job_id, reason="why", **more)

    async def states(self, job_id: str) -> list[str]:
        listed = await self.call("list_snapshots", resource_type="job", id=job_id)
        return [s["state_name"] for s in listed["states"]]

    def description(self, job_id: str) -> str:
        return self.fake.settings(job_id)["description"]

    def test_every_tool_is_covered(self):
        self.assertEqual(
            {t.name for t in schemas.TOOLS}, READS | RUNS | CHANGES | MOVES | CLUSTER_READS | CLUSTER_CHANGES
        )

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
            "list_snapshots": ({"resource_type": "job", "id": job_id}, {"job_id": job_id, "states": []}),
        }
        self.assertEqual(set(expected), READS)
        for tool, (arguments, part) in expected.items():
            with self.subTest(tool):
                answer = await self.call(tool, **arguments)
                self.assertPart(part, answer)
                if tool != "list_workspaces":
                    self.assertEqual(answer["workspace"], self.fake.host)
        self.assertEqual(self.fake.changes, [])

    async def test_runs_are_started_cancelled_and_repaired(self):
        job_id = self.fake.add_job(JOB)
        started = await self.call("run_job", job_id=job_id, parameters={"day": "monday"}, reason="why")
        run_id = started["run_id"]
        self.assertEqual((await self.call("get_run", run_id=run_id))["parameters"], {"day": "monday"})
        await self.call("cancel_run", run_id=run_id, reason="why")
        self.assertEqual((await self.call("get_run", run_id=run_id))["result"], "CANCELED")
        failed = self.fake.add_run(job_id, "FAILED", [self.fake.task("load"), self.fake.task("clean", "SUCCESS")])
        await self.call("repair_run", run_id=failed, reason="why")
        tasks = {t["task_key"]: t for t in (await self.call("get_run", run_id=failed))["tasks"]}
        self.assertPart({"result": "RUNNING", "attempt": 1}, tasks["load"])
        self.assertPart({"result": "SUCCESS", "attempt": 0}, tasks["clean"])

    async def test_a_lost_answer_does_not_start_a_second_run(self):
        job_id = self.fake.add_job(JOB)
        self.fake.lose = 1
        started = await self.call("run_job", job_id=job_id, reason="why")
        self.assertEqual([str(r) for r in self.fake.runs], [started["run_id"]])
        self.assertEqual(len({body["idempotency_token"] for _, body in self.fake.changes}), 1)

    async def test_a_lost_answer_does_not_create_a_second_job(self):
        """Two jobs would both run on the same schedule."""
        self.fake.lose = 1
        self.assertTrue((await self.ask("create_job", definition=JOB, reason="why"))[0])
        (job_id,) = self.fake.jobs
        answer = await self.refused("create_job", definition=JOB, reason="why")
        self.assertPart({"error": "job_already_exists", "job_id": str(job_id)}, answer)
        self.assertEqual(list(self.fake.jobs), [job_id])

    async def test_a_lost_answer_does_not_restore_a_job_twice(self):
        job_id = await self.create()
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        self.fake.lose = 1
        back = {"resource_type": "job", "id": job_id, "reason": "why"}
        self.assertTrue((await self.ask("back_definition", **back))[0])
        (restored,) = self.fake.jobs
        answer = await self.refused("back_definition", **back)
        self.assertPart({"error": "job_already_exists", "job_id": str(restored), "was_job_id": job_id}, answer)
        self.assertEqual(list(self.fake.jobs), [restored])

    async def test_undo_redo_and_rollback(self):
        job_id = await self.create()
        await self.update(job_id, "v2")
        await self.update(job_id, "v3")
        v3 = copy.deepcopy(self.fake.settings(job_id))
        for tool, more, expected in (
            ("back_definition", {}, "v2"),
            ("back_definition", {}, "v1"),
            ("forward_definition", {}, "v2"),
            ("rollback_definition", {"state_name": "created"}, "v1"),
            ("rollback_definition", {"state_name": "to-v3"}, "v3"),
        ):
            moved = await self.move(tool, job_id, **more)
            self.assertPart({"job_id": job_id, "reason": "why"}, moved)
            self.assertEqual(self.description(job_id), expected, tool)
        self.assertEqual(self.fake.settings(job_id), v3)  # all of it, not only the description
        self.assertEqual(await self.states(job_id), ["before-creation", "created", "to-v2", "to-v3"])
        self.assertEqual(len(self.fake.jobs), 1)

    async def test_there_is_nothing_to_redo_or_undo(self):
        job_id = self.fake.add_job(JOB)
        for tool in ("back_definition", "forward_definition"):
            answer = await self.refused(tool, resource_type="job", id=job_id, reason="why")
            self.assertEqual(answer["error"], "no_history")
        await self.update(job_id, "v2")
        await self.move("back_definition", job_id)
        answer = await self.refused("back_definition", resource_type="job", id=job_id, reason="why")
        self.assertEqual(answer["error"], "no_earlier_state_available")
        self.assertEqual(self.description(job_id), "v1")

    async def test_a_deleted_job_comes_back_with_a_new_id_and_its_history(self):
        job_id = await self.create()
        await self.update(job_id, "v2")
        before = copy.deepcopy(self.fake.settings(job_id))
        answer = await self.refused("delete_job", job_id=job_id, reason="why")
        self.assertPart({"requires_confirmation": True, "name": "nightly"}, answer)
        self.assertIn(int(job_id), self.fake.jobs)
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        self.assertEqual(self.fake.jobs, {})

        moved = await self.move("back_definition", job_id)
        new_id = moved["job_id"]
        self.assertPart({"recreated": True, "was_job_id": job_id}, moved)
        self.assertNotEqual(new_id, job_id)
        self.assertEqual(list(self.fake.jobs), [int(new_id)])
        self.assertEqual(self.fake.settings(new_id), before)
        self.assertEqual(await self.states(new_id), ["before-creation", "created", "to-v2", "deleted"])
        self.assertEqual(await self.states(job_id), [])

        await self.move("back_definition", new_id)  # the history goes on under the new id
        self.assertEqual(self.description(new_id), "v1")

    async def test_a_failed_restore_of_a_deleted_job_can_be_tried_again(self):
        job_id = await self.create()
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        self.fake.read_only = True
        refused, _ = await self.ask("back_definition", resource_type="job", id=job_id, reason="why")
        self.assertTrue(refused)
        self.fake.read_only = False
        moved = await self.move("back_definition", job_id)
        self.assertEqual(self.description(moved["job_id"]), "v1")

    async def test_a_restored_job_may_run_as_someone_else(self):
        """Without a run_as a job runs as its creator, and that is now the one who restored it."""
        job_id = self.fake.add_job(JOB)
        self.fake.jobs[int(job_id)].update(creator_user_name="robot@example.com", run_as_user_name="robot@example.com")
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        moved = await self.move("back_definition", job_id)
        self.assertEqual(moved["runs_as"], USER)
        self.assertEqual(moved["runs_as_changed"], {"from": "robot@example.com", "to": USER})

        await self.call("delete_job", job_id=moved["job_id"], reason="why", confirm_delete=True)
        moved = await self.move("back_definition", moved["job_id"])
        self.assertEqual(moved["runs_as"], USER)
        self.assertNotIn("runs_as_changed", moved)

    async def test_who_it_ran_as_is_not_guessed_from_an_older_delete(self):
        job_id = self.fake.add_job(JOB)
        self.fake.jobs[int(job_id)].update(run_as_user_name="robot@example.com")
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        restored = (await self.move("back_definition", job_id))["job_id"]
        del self.fake.jobs[int(restored)]  # deleted in Databricks this time
        self.assertNotIn("runs_as_changed", await self.move("back_definition", restored))

    async def test_the_new_id_is_told_even_if_the_history_cannot_follow(self):
        """On Windows a folder can't be renamed while a file in it is open."""
        job_id = await self.create()
        await self.call("delete_job", job_id=job_id, reason="why", confirm_delete=True)
        with mock.patch.object(Path, "rename", side_effect=PermissionError):
            moved = await self.move("back_definition", job_id)
        self.assertEqual(list(self.fake.jobs), [int(moved["job_id"])])
        self.assertIn("history_warning", moved)
        self.assertEqual(await self.states(job_id), ["before-creation", "created", "deleted"])

    async def test_undoing_the_creation_asks_before_it_deletes(self):
        job_id = await self.create()
        arguments = {"resource_type": "job", "id": job_id, "reason": "why"}
        for tool, more in (("back_definition", {}), ("rollback_definition", {"state_name": "before-creation"})):
            answer = await self.refused(tool, **arguments, **more)
            self.assertPart({"requires_confirmation": True, "would": "delete"}, answer)
        self.assertIn(int(job_id), self.fake.jobs)
        await self.move("back_definition", job_id, confirm_delete=True)
        self.assertEqual(self.fake.jobs, {})
        moved = await self.move("forward_definition", job_id)
        self.assertEqual(self.description(moved["job_id"]), "v1")

    async def test_a_change_made_in_databricks_is_saved_before_ours(self):
        job_id = await self.create()
        by_hand = {**copy.deepcopy(self.fake.settings(job_id)), "description": "by hand"}
        self.fake.set_job(job_id, by_hand)
        self.assertIn("outside-edit", (await self.update(job_id, "ours"))["outside_edit_replaced"])
        await self.move("back_definition", job_id)
        self.assertEqual(self.description(job_id), "by hand")
        self.assertNotIn("outside_edit_replaced", await self.update(job_id, "ours again"))
        self.assertIn("outside-edit", await self.states(job_id))

    async def test_a_job_deleted_in_databricks_can_be_restored(self):
        job_id = await self.create()
        self.fake.jobs.clear()
        moved = await self.move("back_definition", job_id)
        self.assertTrue(moved["recreated"])
        self.assertEqual(self.description(moved["job_id"]), "v1")

    async def test_a_partial_definition_is_refused(self):
        """Databricks replaces the whole job, so sending only the change would erase the rest."""
        job_id = self.fake.add_job(JOB)
        for definition, missing in (
            ({"description": "v2"}, ["name", "tasks"]),
            ({"name": "nightly", "schedule": JOB["schedule"]}, ["tasks"]),
            ({**JOB, "tasks": []}, ["tasks"]),
        ):
            arguments = {"definition": definition, "reason": "why", "change_summary": "what"}
            answer = await self.refused("update_job_definition", job_id=job_id, **arguments)
            self.assertPart({"error": "definition_incomplete", "missing": missing}, answer)
        self.assertEqual(self.fake.changes, [])

    async def test_a_job_deployed_from_source_is_not_changed(self):
        job_id = await self.create()
        await self.update(job_id, "v2")
        source = "/Workspace/bundle/state/metadata.json"
        deployment = {"kind": "BUNDLE", "metadata_file_path": source}
        self.fake.set_job(job_id, {**self.fake.settings(job_id), "deployment": deployment})
        self.fake.requests.clear()
        resource = {"resource_type": "job", "id": job_id}
        for tool, arguments in (
            ("update_job_definition", {"job_id": job_id, "definition": JOB, "change_summary": "what"}),
            ("delete_job", {"job_id": job_id, "confirm_delete": True}),
            ("back_definition", resource),
            ("forward_definition", resource),
            ("rollback_definition", {**resource, "state_name": "created"}),
        ):
            with self.subTest(tool):
                answer = await self.refused(tool, **arguments, reason="why")
                self.assertPart({"error": "job_is_managed", "managed_by": "BUNDLE", "source": source}, answer)
        self.assertEqual(self.fake.changes, [])
        self.assertEqual((await self.call("get_job_definition", job_id=job_id))["managed_by"], "BUNDLE")

    async def test_fields_databricks_did_not_store_are_reported(self):
        task = {**JOB["tasks"][0], "max_retrys": 3, "timeout_seconds": 0}
        wrong = {**JOB, "descriptoin": "x", "tasks": [task]}
        created = await self.call("create_job", definition=wrong, reason="why")
        self.assertCountEqual(created["not_stored"], ["descriptoin", "tasks[load].max_retrys"])
        updated = await self.update(created["job_id"], "v2", colour="red")
        self.assertEqual(updated["not_stored"], ["colour"])
        self.assertNotIn("not_stored", await self.update(created["job_id"], "v3"))

    async def test_what_an_update_removed_is_reported(self):
        full = {**copy.deepcopy(JOB), "run_as": {"user_name": "robot@example.com"}}
        full["tasks"][1]["max_retries"] = 3
        job_id = self.fake.add_job(full)
        arguments = {"reason": "why", "change_summary": "what"}
        answer = await self.call("update_job_definition", job_id=job_id, definition=JOB, **arguments)
        self.assertCountEqual(answer["removed_settings"], ["run_as", "tasks[clean].max_retries"])
        self.assertEqual(answer["runs_as_changed"], {"from": "robot@example.com", "to": USER})
        fewer = {**JOB, "tasks": [{"task_key": "clean", "notebook_task": {"notebook_path": "/clean"}}]}
        answer = await self.call("update_job_definition", job_id=job_id, definition=fewer, **arguments)
        self.assertCountEqual(answer["removed_settings"], ["tasks[load]", "tasks[clean].depends_on"])
        self.assertNotIn("removed_settings", await self.update(job_id, "v2"))

    async def test_a_copy_of_a_deployed_job_is_an_ordinary_job(self):
        """Marked as the bundle's, the copy could not be changed or deleted here."""
        copied = {**JOB, "deployment": {"kind": "BUNDLE", "metadata_file_path": "/x"}, "edit_mode": "UI_LOCKED"}
        created = await self.call("create_job", definition=copied, reason="why")
        self.assertNotIn("not_stored", created)
        job_id = created["job_id"]
        await self.update(job_id, "v2", deployment=copied["deployment"], edit_mode="UI_LOCKED")
        self.assertEqual(self.description(job_id), "v2")
        self.assertFalse({"deployment", "edit_mode"} & set(self.fake.settings(job_id)))

    async def test_a_setting_newer_than_the_sdk_survives_an_undo(self):
        job_id = await self.create(**{NEWER_SETTING: {"a": 1}})
        await self.update(job_id, "v2", **{NEWER_SETTING: {"a": 2}})
        await self.move("back_definition", job_id)
        self.assertEqual(self.fake.settings(job_id)[NEWER_SETTING], {"a": 1})

    async def test_a_job_that_may_not_be_seen_is_not_missing(self):
        """Taken for a deleted one, an undo would create it a second time."""
        job_id = await self.create()
        await self.update(job_id, "v2")
        self.fake.forbidden.add(int(job_id))
        self.fake.requests.clear()
        resource = {"resource_type": "job", "id": job_id, "reason": "why"}
        for tool, arguments in (
            ("get_job_definition", {"job_id": job_id}),
            ("delete_job", {"job_id": job_id, "reason": "why", "confirm_delete": True}),
            ("back_definition", resource),
            ("rollback_definition", {**resource, "state_name": "created"}),
        ):
            with self.subTest(tool):
                refused, text = await self.ask(tool, **arguments)
                self.assertTrue(refused)
                self.assertIn("does not have View", text)
        self.assertEqual(self.fake.changes, [])

    async def test_a_missing_job_is_said_to_be_missing(self):
        update = {"definition": JOB, "change_summary": "what", "reason": "why"}
        for tool, arguments in (
            ("get_job_definition", {}),
            ("update_job_definition", update),
            ("delete_job", {"reason": "why"}),
        ):
            answer = await self.refused(tool, job_id="123", **arguments)
            self.assertPart({"error": "job_not_found", "job_id": "123"}, answer)

    async def test_a_refused_change_leaves_no_state_that_never_was(self):
        job_id = await self.create()
        self.fake.read_only = True
        arguments = {"definition": {**JOB, "description": "v2"}, "reason": "why", "change_summary": "what"}
        self.assertTrue((await self.ask("update_job_definition", job_id=job_id, **arguments))[0])
        self.assertTrue((await self.ask("delete_job", job_id=job_id, reason="why", confirm_delete=True))[0])
        self.assertEqual(await self.states(job_id), ["before-creation", "created"])

    async def test_a_job_with_more_than_a_page_of_tasks_is_kept_whole(self):
        tasks = [{"task_key": f"t{i}", "notebook_task": {"notebook_path": f"/{i}"}} for i in range(250)]
        clusters = [{"job_cluster_key": f"c{i}", "new_cluster": {"num_workers": i}} for i in range(120)]
        job_id = await self.create(tasks=tasks, job_clusters=clusters)
        before = copy.deepcopy(self.fake.settings(job_id))
        definition = (await self.call("get_job_definition", job_id=job_id))["definition"]
        self.assertEqual(definition, before)
        updated = await self.update(job_id, "v2")
        self.assertNotIn("not_stored", updated)
        self.assertEqual(len(self.fake.settings(job_id)["tasks"]), 250)
        await self.move("back_definition", job_id)
        self.assertEqual(self.fake.settings(job_id), before)

    async def test_create_refuses_a_name_that_is_taken_or_missing(self):
        job_id = self.fake.add_job(JOB)
        answer = await self.refused("create_job", definition={**JOB, "name": "NIGHTLY"}, reason="why")
        self.assertPart({"error": "job_already_exists", "job_id": job_id}, answer)
        answer = await self.refused("create_job", definition={"tasks": JOB["tasks"]}, reason="why")
        self.assertEqual(answer["error"], "name_missing")
        self.assertEqual(self.fake.changes, [])

    async def test_a_definition_copied_from_the_databricks_ui_works(self):
        created = await self.call("create_job", definition={"settings": JOB}, reason="why", state_name="first")
        self.assertEqual(created["saved_state_name"], "first")
        self.assertEqual(self.description(created["job_id"]), "v1")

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

    async def test_writes_are_off_by_default(self):
        job_id = self.fake.add_job(JOB)
        app.select_tools(app.read_only())
        app.server._tool_cache.clear()
        async with connect(app.server) as session:
            offered = {t.name for t in (await session.list_tools()).tools}
        self.assertEqual(offered, READS | CLUSTER_READS)
        for tool, arguments in (
            ("delete_job", {"job_id": job_id, "confirm_delete": True}),
            ("run_job", {"job_id": job_id}),
        ):
            refused, text = await self.ask(tool, **arguments, reason="why")
            self.assertTrue(refused)
            self.assertIn("--allow-writes", text)
        self.assertEqual(self.fake.requests, [])

    async def test_every_change_needs_a_reason(self):
        job_id = self.fake.add_job(JOB)
        refused, text = await self.ask("delete_job", job_id=job_id, confirm_delete=True)
        self.assertTrue(refused)
        self.assertIn("reason", text)
        self.assertEqual(self.fake.requests, [])
