"""One Azure token is shared by every client, and never outlives its use. No real login here."""

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from azure.core.credentials import AccessTokenInfo

from lakeward_adf import auth

_SCOPE = "https://management.azure.com/.default"


class _Login:
    """Counts token requests; each is slow enough for other callers to arrive meanwhile."""

    def __init__(self, lifetime=3600, refresh_in=None):
        self.requests, self.lifetime, self.refresh_in = [], lifetime, refresh_in

    def get_token_info(self, *scopes, options=None):
        self.requests.append((scopes, options))
        time.sleep(0.05)
        now = int(time.time())
        refresh_on = now + self.refresh_in if self.refresh_in is not None else None
        return AccessTokenInfo(f"secret-{len(self.requests)}", now + self.lifetime, refresh_on=refresh_on)


class SharedTokenTest(unittest.TestCase):
    def test_clients_calling_together_make_one_request(self):
        from azure.core.exceptions import AzureError
        from azure.mgmt.datafactory import DataFactoryManagementClient

        login = _Login()
        shared = auth._SharedToken(login)
        together = threading.Barrier(8)
        sent = []

        def send(request, **_):  # the HTTP layer: records the token instead of sending it
            sent.append(request.headers["Authorization"])
            raise AzureError("not sent")

        def list_factories(n):
            client = DataFactoryManagementClient(shared, f"sub-{n}", transport=mock.MagicMock(send=send), retry_total=0)
            together.wait()
            with self.assertRaisesRegex(AzureError, "not sent"):
                list(client.factories.list())

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(list_factories, range(8)))
        self.assertEqual(sent, ["Bearer secret-1"] * 8)
        self.assertEqual(shared.get_token(_SCOPE).token, "secret-1")
        self.assertEqual(len(login.requests), 1)

    def test_a_token_near_its_end_is_replaced(self):
        for login in (_Login(lifetime=299), _Login(refresh_in=0)):
            shared = auth._SharedToken(login)
            self.assertEqual([shared.get_token(_SCOPE).token for _ in range(2)], ["secret-1", "secret-2"])

    def test_a_new_login_is_noticed_within_five_minutes(self):
        shared = auth._SharedToken(_Login())
        shared.get_token(_SCOPE)
        with mock.patch.object(auth.time, "time", return_value=time.time() + 301):
            self.assertEqual(shared.get_token(_SCOPE).token, "secret-2")

    def test_claims_skip_the_shared_token_and_drop_it(self):
        login = _Login()
        shared = auth._SharedToken(login)
        shared.get_token(_SCOPE)
        self.assertEqual(shared.get_token_info(_SCOPE, options={"claims": "c"}).token, "secret-2")
        self.assertEqual(shared.get_token_info(_SCOPE, options={"claims": "c"}).token, "secret-3")
        self.assertEqual(login.requests[-1], ((_SCOPE,), {"claims": "c"}))
        self.assertEqual(shared.get_token(_SCOPE).token, "secret-4")

    def test_other_options_do_not_share_a_token(self):
        shared = auth._SharedToken(_Login())
        requests = [{}, {"tenant_id": "t"}, {"enable_cae": True}, {"enable_cae": False}]
        got = [shared.get_token(_SCOPE, **options).token for options in requests]
        self.assertEqual(got, ["secret-1", "secret-2", "secret-3", "secret-1"])

    def test_a_failed_request_is_not_remembered(self):
        login = _Login()
        shared = auth._SharedToken(login)
        with mock.patch.object(login, "get_token_info", side_effect=OSError), self.assertRaises(OSError):
            shared.get_token(_SCOPE)
        self.assertEqual(shared.get_token(_SCOPE).token, "secret-1")

    def test_the_token_is_not_in_the_repr(self):
        shared = auth._SharedToken(_Login())
        shared.get_token(_SCOPE)
        self.assertNotIn("secret", repr(shared))

    def test_threads_get_the_same_credential(self):
        auth._credential.cache_clear()
        self.addCleanup(auth._credential.cache_clear)
        slow = mock.Mock(side_effect=lambda: time.sleep(0.05))
        with mock.patch.object(auth, "DefaultAzureCredential", slow), ThreadPoolExecutor(8) as pool:
            got = list(pool.map(lambda _: auth.get_credential(), range(8)))
        self.assertEqual((len({id(c) for c in got}), slow.call_count), (1, 1))


if __name__ == "__main__":
    unittest.main()
