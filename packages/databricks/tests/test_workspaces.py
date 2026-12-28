"""Which workspace a call goes to, and with whose login."""

import json
import os
from unittest import mock

from fake_databricks import DatabricksTest

from lakeward_databricks.tools import workspaces


class WorkspacesTest(DatabricksTest):
    def setUp(self):
        super().setUp()
        self.other = self.another_workspace("token-2")
        self.dev = {"host": self.fake.url, "token": "token-1"}
        self.prod = {"host": self.other.url, "token": "token-2"}

    async def host(self, **arguments) -> str:
        """Where a call really arrived, which must also be where the answer says it came from."""
        self.fake.requests.clear()
        self.other.requests.clear()
        answer = await self.call("whoami", **arguments)
        reached = [f.host for f in (self.fake, self.other) if f.requests]
        self.assertEqual(reached, [answer["workspace"]])
        return reached[0]

    async def listed(self) -> dict[str, bool]:
        """{workspace: is it the default}"""
        return {w["workspace"]: w["default"] for w in (await self.call("list_workspaces"))["workspaces"]}

    async def test_a_workspace_is_named_by_profile_or_host(self):
        self.profiles(DEFAULT=self.dev, prod=self.prod)
        self.assertEqual(await self.listed(), {"DEFAULT": True, "prod": False})
        self.assertEqual(await self.host(), self.fake.host)
        for name in ("prod", self.other.host, self.other.url, f"{self.other.url}/?o=42"):
            self.assertEqual(await self.host(workspace=name), self.other.host, name)

    async def test_the_variables_win_over_the_default_profile(self):
        self.profiles(DEFAULT=self.dev)
        os.environ.update(DATABRICKS_HOST=self.other.url, DATABRICKS_TOKEN="token-2")
        self.assertEqual(await self.listed(), {"DEFAULT": False, "(environment)": True})
        self.assertEqual(await self.host(), self.other.host)

    async def test_a_named_profile_is_used_even_with_the_variables_set(self):
        self.profiles(dev=self.dev)
        os.environ.update(DATABRICKS_HOST=self.other.url, DATABRICKS_TOKEN="token-2")
        self.assertEqual(await self.host(workspace="dev"), self.fake.host)
        self.assertEqual({token for *_, token in self.fake.requests}, {"token-1"})

    async def test_other_logins_in_the_variables_do_not_break_a_profile(self):
        """ARM_* are set for Terraform on many machines, DATABRICKS_CLIENT_* on build servers."""
        self.profiles(dev=self.dev)
        for variables in (
            {"ARM_CLIENT_ID": "app", "ARM_TENANT_ID": "tenant", "ARM_CLIENT_SECRET": "hidden"},
            {"DATABRICKS_CLIENT_ID": "app", "DATABRICKS_CLIENT_SECRET": "hidden"},
            {"DATABRICKS_AUTH_TYPE": "oauth-m2m"},
            {"DATABRICKS_WORKSPACE_ID": "7"},
        ):
            with self.subTest(variables), mock.patch.dict(os.environ, variables):
                workspaces._api.cache_clear()
                self.assertEqual(await self.host(workspace="dev"), self.fake.host)
                self.assertEqual(self.fake.workspace_ids, {"42"})  # its own, not the variable's

    async def test_a_service_principal_profile_with_a_token_in_the_variables(self):
        self.fake.oauth_client = ("app", "app-secret")
        self.profiles(dev={"host": self.fake.url, "client_id": "app", "client_secret": "app-secret"})
        self.assertEqual(await self.host(workspace="dev"), self.fake.host)
        self.assertEqual({token for *_, token in self.fake.requests}, {"oauth-token"})
        workspaces._api.cache_clear()
        os.environ.update(DATABRICKS_HOST=self.other.url, DATABRICKS_TOKEN="token-2")
        self.assertEqual(await self.host(workspace="dev"), self.fake.host)
        self.assertEqual({token for *_, token in self.fake.requests}, {"oauth-token"})

    async def test_the_token_in_the_variables_is_not_sent_to_another_host(self):
        os.environ.update(DATABRICKS_HOST=self.other.url, DATABRICKS_TOKEN="token-2", PATH="")
        self.profiles(dev={"host": self.fake.url})  # logged in some other way
        await self.ask("whoami", workspace="dev")
        self.assertNotIn("token-2", {token for *_, token in self.fake.requests})

    async def test_the_default_profile_does_not_leak_into_the_others(self):
        os.environ["PATH"] = ""  # no command line tool that could log in instead
        self.profiles(DEFAULT=self.dev, no_host={"token": "token-2"}, no_token={"host": self.other.url})
        self.assertEqual(await self.listed(), {"DEFAULT": True, "no_token": False})
        refused, _ = await self.ask("whoami", workspace="no_token")
        self.assertTrue(refused)
        self.assertNotIn("token-1", {token for *_, token in self.other.requests})

    async def test_the_default_can_be_chosen(self):
        self.profiles(__settings__={"default_profile": "prod"}, DEFAULT=self.dev, prod=self.prod)
        self.assertEqual(await self.listed(), {"DEFAULT": False, "prod": True})
        self.assertEqual(await self.host(), self.other.host)
        os.environ["DATABRICKS_CONFIG_PROFILE"] = "DEFAULT"
        self.assertEqual(await self.listed(), {"DEFAULT": True, "prod": False})
        self.assertEqual(await self.host(), self.fake.host)

    async def test_a_profile_called_environment_is_a_profile(self):
        self.profiles(DEFAULT=self.dev, environment=self.prod)
        self.assertEqual(await self.host(workspace="environment"), self.other.host)
        os.environ.update(DATABRICKS_HOST=self.fake.url, DATABRICKS_TOKEN="token-1")
        self.assertEqual(await self.host(workspace="environment"), self.other.host)
        self.assertEqual(await self.host(workspace="(environment)"), self.fake.host)

    async def test_without_a_default_the_human_has_to_choose(self):
        self.profiles(dev=self.dev, prod=self.prod)
        answer = await self.refused("whoami")
        self.assertIn("list_workspaces", answer["error"])
        self.assertEqual(self.fake.requests + self.other.requests, [])

    async def test_the_only_login_is_used_without_being_named(self):
        self.profiles(dev=self.dev)
        self.assertEqual(await self.host(), self.fake.host)
        self.profiles(__settings__={"default_profile": "gone"}, dev=self.dev)  # chosen, but missing: not a guess
        await self.refused("whoami")

    async def test_a_config_file_that_cannot_be_read_does_not_show_its_content(self):
        for content in (
            b"token = hidden\n",
            b"[dev]\nhost\nhidden-token\n",
            "[dev]\ntoken = hidden\n".encode("utf-16"),
        ):
            with self.subTest(content):
                self.config.write_bytes(content)
                for tool in ("list_workspaces", "whoami"):
                    text = (await self.refused(tool))["error"]
                    self.assertIn(self.config.name, text)
                    self.assertNotIn("hidden", text)

    async def test_without_any_login_the_answer_says_how_to_log_in(self):
        self.config.unlink()
        self.assertIn("databricks auth login", (await self.call("list_workspaces"))["note"])
        self.assertIn("databricks auth login", (await self.refused("whoami"))["error"])

    async def test_account_logins_are_hidden(self):
        account = {"host": "https://accounts.azuredatabricks.net", "account_id": "a", "token": "t"}
        self.profiles(DEFAULT=account, dev=self.dev)
        self.assertEqual(await self.listed(), {"dev": False})
        await self.refused("whoami", workspace="DEFAULT")

    async def test_a_host_without_a_login_never_gets_a_request(self):
        """A name can come from a text the model read: it must not get the user's token."""
        self.profiles(DEFAULT=self.dev)
        os.environ["DATABRICKS_TOKEN"] = "token-1"
        for name in (self.other.url, self.other.host, f"{self.fake.host}@{self.other.host}"):
            answer = await self.refused("whoami", workspace=name)
            self.assertIn("list_workspaces", answer["error"])
        self.assertEqual(self.fake.requests + self.other.requests, [])

    async def test_two_logins_for_one_host_have_to_be_told_apart(self):
        self.fake.tokens.add("token-admin")
        self.profiles(me=self.dev, admin={**self.dev, "token": "token-admin"})
        answer = await self.refused("whoami", workspace=self.fake.host)
        self.assertIn("me, admin", answer["error"])
        self.assertEqual(self.fake.requests, [])
        for name, token in (("me", "token-1"), ("admin", "token-admin")):
            await self.host(workspace=name)
            self.assertEqual({sent for *_, sent in self.fake.requests}, {token})

    async def test_the_history_belongs_to_the_workspace_and_not_to_the_login(self):
        self.profiles(me=self.dev, admin=self.dev)
        definition = {"name": "nightly", "tasks": [{"task_key": "load"}]}
        created = await self.call("create_job", workspace="me", definition=definition, reason="why")
        job = {"resource_type": "job", "id": created["job_id"]}
        self.assertEqual(len((await self.call("list_snapshots", workspace="admin", **job))["states"]), 2)

    async def test_workspaces_that_share_a_host_are_kept_apart(self):
        """A URL with another workspace's id must not reach this one, and job ids can be the same in both."""
        self.fake.workspace_id = None
        self.profiles(one={**self.dev, "workspace_id": "111"}, two={**self.dev, "host": f"{self.fake.url}/?o=222"})
        for shared in ("111", "222"):
            self.fake.workspace_ids.clear()
            answer = await self.call("whoami", workspace=f"{self.fake.url}/?o={shared}")
            self.assertEqual((answer["workspace_id"], self.fake.workspace_ids), (shared, {shared}))
        self.fake.requests.clear()
        self.assertTrue((await self.ask("whoami", workspace=f"{self.fake.url}/?o=333"))[0])
        self.assertEqual(self.fake.requests, [])

        definition = {"name": "nightly", "tasks": [{"task_key": "load"}]}
        created = await self.call("create_job", workspace="one", definition=definition, reason="why")
        job = {"resource_type": "job", "id": created["job_id"]}
        self.assertEqual((await self.call("list_snapshots", workspace="two", **job))["states"], [])

    async def test_the_id_in_a_url_must_be_the_one_of_the_only_login(self):
        self.profiles(dev=self.dev)
        self.assertTrue((await self.ask("whoami", workspace=f"{self.fake.url}/?o=333"))[0])
        self.assertEqual(self.fake.requests, [])

    async def test_a_new_login_is_used_without_a_restart(self):
        await self.host()
        self.fake.tokens = {"token-new"}
        self.assertTrue((await self.ask("whoami"))[0])
        self.profiles(DEFAULT={**self.dev, "token": "token-new"})
        await self.host()
        self.profiles(DEFAULT=self.prod)
        self.assertEqual(await self.host(), self.other.host)

    async def test_no_secret_is_shown(self):
        broken = {**self.prod, "token": "hidden-1", "client_id": "app", "client_secret": "hidden-2"}
        self.profiles(DEFAULT={**self.dev, "token": "hidden-3"}, broken=broken)
        os.environ.update(DATABRICKS_HOST=self.other.url, DATABRICKS_TOKEN="hidden-4")
        listed = await self.call("list_workspaces")
        self.assertEqual({key for row in listed["workspaces"] for key in row}, {"workspace", "host", "default"})
        for workspace in ("DEFAULT", "broken", "(environment)", "unknown"):
            refused, text = await self.ask("whoami", workspace=workspace)
            self.assertTrue(refused, workspace)
            self.assertNotIn("hidden", text + json.dumps(listed))
