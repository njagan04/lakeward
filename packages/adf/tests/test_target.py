"""Which subscription and resource group a call goes to."""

import unittest
from unittest import mock

from azure.core.exceptions import HttpResponseError, ODataV4Format

from lakeward_adf.tools import factories

S1 = "00000000-0000-0000-0000-000000000001"
S2 = "00000000-0000-0000-0000-000000000002"
FACTORIES = {
    S1: [{"factory_name": "sales-one", "resource_group": "rg-one"}],
    S2: [{"factory_name": "sales-two", "resource_group": "rg-two"}],
}


class TargetTest(unittest.TestCase):
    def setUp(self):
        factories._FOUND.clear()
        for name, value in (
            ("default_subscription", lambda: S1),
            ("_subscriptions", lambda: [S1, S2]),
            ("_factories_in", lambda sub: FACTORIES[sub]),
        ):
            patcher = mock.patch.object(factories, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_factory_in_another_subscription_uses_that_subscription(self):
        target = factories.resolve_target({"factory_name": "sales-two"})
        self.assertEqual((target["subscription_id"], target["resource_group"]), (S2, "rg-two"))

    def test_factory_in_default_subscription(self):
        target = factories.resolve_target({"factory_name": "sales-one"})
        self.assertEqual((target["subscription_id"], target["resource_group"]), (S1, "rg-one"))

    def test_factory_created_after_a_miss_is_found(self):
        with self.assertRaises(factories.TargetError):
            factories.resolve_target({"factory_name": "sales-new"})
        FACTORIES[S2].append({"factory_name": "sales-new", "resource_group": "rg-new"})
        self.addCleanup(FACTORIES[S2].pop)
        self.assertEqual(factories.resolve_target({"factory_name": "sales-new"})["resource_group"], "rg-new")

    def test_resource_group_without_subscription_finds_the_subscription(self):
        target = factories.resolve_target({"factory_name": "sales-two", "resource_group": "rg-two"})
        self.assertEqual((target["subscription_id"], target["resource_group"]), (S2, "rg-two"))

    def test_explicit_subscription_and_group_need_no_lookup(self):
        with mock.patch.object(factories, "_locate", side_effect=AssertionError("no lookup")):
            target = factories.resolve_target(
                {"factory_name": "sales-two", "subscription_id": S2, "resource_group": "rg-two"}
            )
        self.assertEqual(target["subscription_id"], S2)

    def test_explicit_subscription_is_searched_alone(self):
        with self.assertRaisesRegex(factories.TargetError, S1):
            factories.resolve_target({"factory_name": "sales-two", "subscription_id": S1})

    def test_a_subscription_azure_refuses_is_not_reported_as_not_found(self):
        def refuse(sub):
            exc = HttpResponseError("The client 'my-object-id' may not do this")
            exc.error = ODataV4Format({"code": "AuthorizationFailed", "message": exc.message})
            raise exc

        with mock.patch.object(factories, "_factories_in", refuse):
            for call in ({}, {"subscription_id": S1}):
                with self.assertRaises(factories.TargetError) as caught:
                    factories.resolve_target({"factory_name": "sales-one", **call})
                self.assertIn("AuthorizationFailed", str(caught.exception))
                self.assertNotIn("not found", str(caught.exception))
                self.assertNotIn("my-object-id", str(caught.exception))

    def test_a_login_without_subscriptions_is_told_so(self):
        with mock.patch.object(factories, "_subscriptions", lambda: []):
            self.assertIn("no subscriptions", factories.list_factories()["note"])


class ClientReuseTest(unittest.TestCase):
    def test_one_client_per_subscription(self):
        from lakeward_adf.tools import _shared

        _shared._client.cache_clear()
        with (
            mock.patch.object(_shared, "DataFactoryManagementClient", side_effect=lambda cred, sub, **_: object()),
            mock.patch.object(_shared, "get_credential"),
        ):
            self.assertIs(_shared._client(S1), _shared._client(S1))
            self.assertIsNot(_shared._client(S1), _shared._client(S2))
        _shared._client.cache_clear()


if __name__ == "__main__":
    unittest.main()
