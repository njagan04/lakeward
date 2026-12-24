from functools import cache

from azure.core.credentials import TokenCredential
from azure.identity import DefaultAzureCredential


@cache
def get_credential() -> TokenCredential:
    """
    The user's own Azure login: az login, azd, VS Code, managed identity, or the standard
    AZURE_TENANT_ID / AZURE_CLIENT_ID / AZURE_CLIENT_SECRET env vars. Never tool arguments.
    Cached so the token is reused across tool calls.
    """
    return DefaultAzureCredential()
