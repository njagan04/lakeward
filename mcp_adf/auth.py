from functools import lru_cache

from azure.core.credentials import TokenCredential
from azure.identity import ClientSecretCredential, DefaultAzureCredential


@lru_cache(maxsize=None)
def get_credential(tenant_id: str | None, client_id: str | None, client_secret: str | None) -> TokenCredential:
    """
    Explicit service principal when all three ADF_* values are set; otherwise
    DefaultAzureCredential (az login, managed identity, AZURE_* env vars, ...).
    Cached so the token cache survives across tool calls.
    """
    if tenant_id and client_id and client_secret:
        return ClientSecretCredential(tenant_id=tenant_id, client_id=client_id, client_secret=client_secret)
    return DefaultAzureCredential()
