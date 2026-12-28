import os
import sys
from pathlib import Path

from lakeward_adf import schemas
from lakeward_core.server import PlatformServer

# Auth is the ambient Azure login (auth.get_credential). No tool takes credentials, so a
# caller can't pass any: an unknown argument is rejected before the tool runs.

# Tools that read or change a definition: their answer says if the factory is connected to Git.
_DEFINITIONS = {
    t.name for t in schemas.TOOLS if "definition" in t.name or t.name.startswith("create_") or t.name == "get_trigger"
}


def _invoke(name: str, arguments: dict) -> tuple[dict, str | None]:
    # Here, not at the top of the file: it loads the Azure SDK (see PlatformServer.list_tools).
    from lakeward_adf.tools import TOOL_REGISTRY
    from lakeward_adf.tools.factories import TargetError, git_note, resolve_target

    fn = TOOL_REGISTRY[name]
    if name == "list_factories":
        return fn(subscription_id=arguments.get("subscription_id")), None
    try:
        target = resolve_target(arguments)
    except TargetError as exc:
        return {"error": str(exc)}, None
    result = fn(**{**arguments, **target})
    return result, git_note(**target) if name in _DEFINITIONS and "error" not in result else None


app = PlatformServer(
    title="Azure Data Factory",
    target="factory",
    tools=schemas.TOOLS,
    # Workflow guidance (diagnose -> propose -> execute -> verify -> undo), sent to the client
    # on connect so every user gets it without pasting project instructions.
    instructions=Path(__file__).with_name("instructions.md").read_text(encoding="utf-8"),
    code="lakeward_adf.tools",
    invoke=_invoke,
    search_examples="'why did a pipeline fail' or 'undo a dataset change'",
    synonyms={"job": "pipeline", "schedule": "trigger"},
)


# Renamed settings. Fail closed rather than silently run as a different identity
# (DefaultAzureCredential would otherwise fall back to the user's own az login).
_RENAMED = {
    "ADF_TENANT_ID": "AZURE_TENANT_ID",
    "ADF_CLIENT_ID": "AZURE_CLIENT_ID",
    "ADF_CLIENT_SECRET": "AZURE_CLIENT_SECRET",
    "ADF_SUBSCRIPTION_ID": "AZURE_SUBSCRIPTION_ID",
}


def _check_renamed_settings() -> None:
    if old := [k for k in _RENAMED if os.environ.get(k)]:
        sys.exit("lakeward-adf: rename " + ", ".join(f"{k} -> {_RENAMED[k]}" for k in old))


def main() -> None:
    _check_renamed_settings()
    app.main()


if __name__ == "__main__":
    main()
