"""Clusters: reading, switching on and off, and changing with undo."""

from unittest import mock

from fake_databricks import NEWER_SETTING, DatabricksTest

SPEC = {
    "cluster_name": "shared",
    "spark_version": "15.4.x-scala2.12",
    "node_type_id": "Standard_D4ds_v5",
    "autoscale": {"min_workers": 1, "max_workers": 4},
    "autotermination_minutes": 30,
    "spark_conf": {"spark.sql.shuffle.partitions": "200"},
}


class ClustersTest(DatabricksTest):
    def setUp(self):
        super().setUp()
        self.cluster = self.fake.add_cluster(**SPEC)

    def set_state(self, state: str) -> None:
        self.fake.clusters[self.cluster]["state"] = state

    async def update(self, call=None, *, workers: int, **more) -> dict:
        """What a client does: read the definition, edit it, send all of it back."""
        definition = (await self.call("get_cluster_definition", cluster_id=self.cluster))["definition"]
        definition = {**definition, "autoscale": {"min_workers": 1, "max_workers": workers}}
        summary = {"reason": "why", "change_summary": f"up to {workers} workers"}
        call = call or self.call
        return await call(
            "update_cluster_definition", **{"cluster_id": self.cluster, "definition": definition, **summary, **more}
        )

    async def move(self, tool: str, call=None, **more) -> dict:
        return await (call or self.call)(tool, resource_type="cluster", id=self.cluster, reason="why", **more)

    @property
    def workers(self) -> int:
        return self.fake.clusters[self.cluster]["spec"]["autoscale"]["max_workers"]

    async def test_the_list(self):
        """Without the clusters jobs make for themselves, and past the first page."""
        self.fake.add_cluster(source="JOB", **SPEC)
        for _ in range(120):
            self.fake.add_cluster(**SPEC)
        listed = await self.call("list_clusters", limit=1000)
        self.assertEqual(len(listed["clusters"]), 121)
        self.assertNotIn("more", listed)
        row = {"cluster_id": self.cluster, "name": "shared", "state": "TERMINATED", "workers": "1-4"}
        self.assertPart({**row, "stops_after_idle_minutes": 30}, listed["clusters"][0])
        listed = await self.call("list_clusters", limit=2)
        self.assertEqual(len(listed["clusters"]), 2)
        self.assertIn("121", listed["more"])

    async def test_the_definition_is_what_the_user_set(self):
        self.fake.clusters[self.cluster]["termination_reason"] = {"code": "INACTIVITY", "type": "SUCCESS"}
        shown = await self.call("get_cluster_definition", cluster_id=self.cluster)
        self.assertEqual(shown["definition"], SPEC)
        self.assertEqual(shown["termination_reason"]["code"], "INACTIVITY")
        self.set_state("RUNNING")
        self.assertNotIn("termination_reason", await self.call("get_cluster_definition", cluster_id=self.cluster))

    async def test_the_events(self):
        """Newest first; without the whole definitions some of them carry."""
        reason = {"code": "INIT_SCRIPT_FAILURE", "type": "CLIENT_ERROR"}
        self.fake.events[self.cluster] = [
            {"timestamp": 1000 * i, "type": "TERMINATING", "details": {"reason": reason, "attributes": SPEC}}
            for i in range(1, 131)
        ]
        listed = await self.call("get_cluster_events", cluster_id=self.cluster, limit=120)
        self.assertEqual(len(listed["events"]), 120)
        self.assertIn("more", listed)
        first = {"time": "1970-01-01T00:02:10+00:00", "type": "TERMINATING", "reason": reason}
        self.assertEqual(listed["events"][0], first)
        self.assertNotIn("more", await self.call("get_cluster_events", cluster_id=self.cluster, limit=130))

    async def test_starting_and_stopping(self):
        for tool, state, path in (
            ("start_cluster", "TERMINATED", "clusters/start"),
            ("restart_cluster", "RUNNING", "clusters/restart"),
            ("terminate_cluster", "RUNNING", "clusters/delete"),
        ):
            with self.subTest(tool):
                self.set_state(state)
                self.fake.requests.clear()
                answer = await self.call(tool, cluster_id=self.cluster, reason="why")
                self.assertEqual(answer["was"], state)
                self.assertEqual(self.fake.changes, [(path, {"cluster_id": self.cluster})])

    async def test_what_a_start_may_cost_is_told(self):
        answer = await self.call("start_cluster", cluster_id=self.cluster, reason="why")
        self.assertEqual(answer["stops_after_idle_minutes"], 30)
        forever = self.fake.add_cluster(**{**SPEC, "autotermination_minutes": 0})
        answer = await self.call("start_cluster", cluster_id=forever, reason="why")
        self.assertEqual(answer["stops_after_idle_minutes"], "never")

    async def test_the_wrong_state_is_an_error_and_not_a_silent_success(self):
        """Databricks answers these with OK, and does nothing."""
        for tool, state in (
            ("start_cluster", "RUNNING"),
            ("restart_cluster", "TERMINATED"),
            ("terminate_cluster", "TERMINATED"),
        ):
            self.set_state(state)
            answer = await self.refused(tool, cluster_id=self.cluster, reason="why")
            self.assertEqual((answer["error"], answer["was"]), ("wrong_state", state))
        self.assertEqual(self.fake.changes, [])

    async def test_undo_redo_and_rollback(self):
        self.assertPart({"updated": True, "restarted": False}, await self.update(workers=8, state_name="eight"))
        await self.update(workers=2)
        for tool, more, workers in (
            ("back_definition", {}, 8),
            ("back_definition", {}, 4),
            ("forward_definition", {}, 8),
            ("rollback_definition", {"state_name": "initial"}, 4),
        ):
            await self.move(tool, **more)
            self.assertEqual(self.workers, workers)
        # The default Databricks adds to an edited cluster must not look like somebody else's edit.
        added = {"apply_policy_default_values": False}
        self.assertEqual(self.fake.clusters[self.cluster]["spec"], {**SPEC, **added})
        self.assertEqual(self.fake.clusters[self.cluster]["state"], "TERMINATED")
        listed = await self.call("list_snapshots", resource_type="cluster", id=self.cluster)
        self.assertEqual([s["state_name"] for s in listed["states"]], ["initial", "eight", "up-to-2-workers"])

    async def test_a_running_cluster_is_not_restarted_without_a_yes(self):
        """A restart stops the work of everybody on it."""
        await self.update(workers=8)
        self.set_state("RUNNING")
        self.fake.requests.clear()
        for asked in (await self.update(self.refused, workers=2), await self.move("back_definition", self.refused)):
            self.assertPart({"requires_confirmation": True, "would": "restart"}, asked)
        self.assertEqual((self.fake.changes, self.workers), ([], 8))

        moved = await self.move("back_definition", confirm_restart=True)
        self.assertTrue(moved["restarted"])
        self.assertEqual(self.workers, 4)
        self.set_state("RUNNING")
        self.assertTrue((await self.update(workers=2, confirm_restart=True))["restarted"])

    async def test_nothing_is_changed_or_recorded_while_it_starts(self):
        self.set_state("PENDING")
        self.assertEqual((await self.update(self.refused, workers=2))["error"], "wrong_state")
        listed = await self.call("list_snapshots", resource_type="cluster", id=self.cluster)
        self.assertEqual((self.fake.changes, listed["states"]), ([], []))

    async def test_an_edit_made_in_databricks_is_kept(self):
        await self.update(workers=8)
        self.fake._set_cluster(self.cluster, {**SPEC, "autotermination_minutes": 10})
        self.assertIn("outside_edit_replaced", await self.update(workers=2))
        await self.move("rollback_definition", state_name="outside-edit")
        self.assertEqual(self.fake.clusters[self.cluster]["spec"]["autotermination_minutes"], 10)

    async def test_what_an_update_lost_is_reported(self):
        self.fake._set_cluster(self.cluster, {**SPEC, NEWER_SETTING: 1})
        definition = {**SPEC, "spark_conf": {}, "misspelled": 1, "cluster_id": self.cluster}
        arguments = {"cluster_id": self.cluster, "definition": definition, "reason": "why", "change_summary": "less"}
        answer = await self.call("update_cluster_definition", **arguments)
        self.assertEqual(answer["not_stored"], ["misspelled"])
        self.assertEqual(sorted(answer["removed_settings"]), [NEWER_SETTING, "spark_conf.spark.sql.shuffle.partitions"])
        await self.move("back_definition")
        self.assertEqual(self.fake.clusters[self.cluster]["spec"][NEWER_SETTING], 1)

    async def test_a_value_databricks_changed_is_reported(self):
        """As a cluster policy does."""
        stored = self.fake._set_cluster
        with mock.patch.object(
            self.fake, "_set_cluster", lambda i, spec: stored(i, {**spec, "autotermination_minutes": 20})
        ):
            self.assertEqual((await self.update(workers=8))["not_stored"], ["autotermination_minutes"])

    async def test_a_resize_in_databricks_is_not_undone_by_an_update(self):
        """It changes the size of the cluster, but may leave the settings it was made with."""
        self.fake.clusters[self.cluster]["autoscale"] = {"min_workers": 3, "max_workers": 9, "target_workers": 3}
        shown = await self.call("get_cluster_definition", cluster_id=self.cluster)
        self.assertEqual(shown["definition"]["autoscale"], {"min_workers": 3, "max_workers": 9})
        self.fake.clusters[self.cluster] |= {"autoscale": None, "num_workers": 5}
        definition = (await self.call("get_cluster_definition", cluster_id=self.cluster))["definition"]
        self.assertEqual((definition["num_workers"], "autoscale" in definition), (5, False))

    async def test_the_question_names_the_state_an_undo_goes_to(self):
        await self.update(workers=8)
        self.set_state("RUNNING")
        self.assertEqual((await self.move("back_definition", self.refused))["target_state"], "initial")

    async def test_a_change_that_cannot_be_read_back_is_not_called_a_failure(self):
        """A second try would restart the cluster again."""
        edit = self.fake._post_clusters_edit

        def edit_and_hide(**arguments):
            edit(**arguments)
            self.fake.forbidden.add(self.cluster)

        with mock.patch.object(self.fake, "_post_clusters_edit", edit_and_hide):
            answer = await self.update(workers=8)
        self.assertTrue(answer["updated"])
        self.assertIn("Don't repeat it", answer["warning"])

    async def test_a_cluster_without_a_definition_is_not_changed(self):
        del self.fake.clusters[self.cluster]["spec"]
        self.assertEqual((await self.move("back_definition", self.refused))["error"], "no_definition")

    async def test_only_the_changes_are_not_a_definition(self):
        definition = {"num_workers": 2}
        arguments = {"cluster_id": self.cluster, "definition": definition, "reason": "why", "change_summary": "less"}
        answer = await self.refused("update_cluster_definition", **arguments)
        self.assertEqual((answer["error"], self.fake.changes), ("definition_incomplete", []))

    async def test_a_cluster_of_a_job_is_left_alone(self):
        self.cluster = self.fake.add_cluster("RUNNING", source="JOB", **SPEC)
        for answer in (
            await self.refused("terminate_cluster", cluster_id=self.cluster, reason="why"),
            await self.move("back_definition", self.refused),
        ):
            self.assertPart({"error": "cluster_is_managed", "managed_by": "JOB"}, answer)
        self.assertEqual(self.fake.changes, [])

    async def test_a_missing_cluster_and_a_forbidden_one_are_different(self):
        self.fake.forbidden.add(self.cluster)
        refused, text = await self.ask("get_cluster_definition", cluster_id=self.cluster)
        self.assertTrue(refused)
        self.assertIn("does not have Attach permissions", text)
        for tool in ("get_cluster_definition", "get_cluster_events"):
            answer = await self.refused(tool, cluster_id="0101-000000-gone")
            self.assertEqual(answer["error"], "cluster_not_found", tool)

    async def test_a_cluster_id_is_not_a_job(self):
        answer = await self.refused("back_definition", resource_type="job", id=self.cluster, reason="why")
        self.assertEqual(answer["error"], "job_not_found")
