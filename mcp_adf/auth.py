import threading
import time
from functools import cache

from azure.core.credentials import AccessToken, AccessTokenInfo, TokenCredential, TokenRequestOptions
from azure.identity import DefaultAzureCredential


class _SharedToken:
    """
    Lets every SDK client use one token. Each client keeps its own, and the az, azd and
    PowerShell logins start a new process for each request, so without this a search over
    many subscriptions starts one process per subscription. Tokens stay in memory.
    """

    # Also the longest a token is shared: clients keep theirs until it expires, so a longer time
    # saves little, and after a new `az login` the old account's token would be handed out.
    _MARGIN = 300

    def __init__(self, credential: DefaultAzureCredential):
        self._credential = credential
        self._lock = threading.Lock()
        self._tokens: dict[tuple, tuple[float, AccessTokenInfo]] = {}  # request -> (use until, token)

    def get_token_info(self, *scopes: str, options: TokenRequestOptions | None = None) -> AccessTokenInfo:
        options = {k: v for k, v in (options or {}).items() if v}
        if "claims" in options:  # Azure refused the token in use: forget it and ask for a new one
            with self._lock:
                self._tokens.clear()
            return self._credential.get_token_info(*scopes, options=options)
        key = (scopes, *sorted(options.items()))
        with self._lock:  # held during the request, so that callers at the same time share it
            until, token = self._tokens.get(key, (0, None))
            now = time.time()
            if now >= until:
                token = self._credential.get_token_info(*scopes, options=options)
                refresh = token.refresh_on or token.expires_on - self._MARGIN
                self._tokens[key] = (min(refresh, now + self._MARGIN), token)
            return token

    def get_token(self, *scopes: str, **options) -> AccessToken:
        token = self.get_token_info(*scopes, options=options)
        return AccessToken(token.token, token.expires_on)


_creating = threading.Lock()


@cache
def _credential() -> TokenCredential:
    return _SharedToken(DefaultAzureCredential())


def get_credential() -> TokenCredential:
    """
    The user's own Azure login: az login, azd, VS Code, managed identity, or the standard
    AZURE_TENANT_ID / AZURE_CLIENT_ID / AZURE_CLIENT_SECRET env vars. Never tool arguments.
    One for the life of the server, so the token is reused across tool calls and clients.
    """
    with _creating:  # @cache alone lets two threads create one each
        return _credential()
