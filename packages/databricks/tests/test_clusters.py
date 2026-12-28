"""Clusters: reading, switching on and off, and changing with undo."""

from fake_databricks import DatabricksTest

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

    async def test_a_resize_in_databricks_is_not_undone_by_an_update(self):
        """It changes the size of the cluster, but may leave the settings it was made with."""
        self.fake.clusters[self.cluster]["autoscale"] = {"min_workers": 3, "max_workers": 9, "target_workers": 3}
        shown = await self.call("get_cluster_definition", cluster_id=self.cluster)
        self.assertEqual(shown["definition"]["autoscale"], {"min_workers": 3, "max_workers": 9})
        self.fake.clusters[self.cluster] |= {"autoscale": None, "num_workers": 5}
        definition = (await self.call("get_cluster_definition", cluster_id=self.cluster))["definition"]
        self.assertEqual((definition["num_workers"], "autoscale" in definition), (5, False))

    async def test_a_missing_cluster_and_a_forbidden_one_are_different(self):
        self.fake.forbidden.add(self.cluster)
        refused, text = await self.ask("get_cluster_definition", cluster_id=self.cluster)
        self.assertTrue(refused)
        self.assertIn("does not have Attach permissions", text)
        for tool in ("get_cluster_definition", "get_cluster_events"):
            answer = await self.refused(tool, cluster_id="0101-000000-gone")
            self.assertEqual(answer["error"], "cluster_not_found", tool)
