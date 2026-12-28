from pathlib import Path

from lakeward_core.server import PlatformServer
from lakeward_databricks import schemas

# Auth is the user's own Databricks login (see tools/workspaces.py). No tool takes credentials,
# so a caller can't pass any: an unknown argument is rejected before the tool runs.


def _invoke(name: str, arguments: dict) -> tuple[dict, None]:
    # Here, not at the top of the file: it loads the Databricks SDK (see PlatformServer.list_tools).
    from lakeward_databricks.tools import clusters, history, jobs, runs, workspaces

    fn = next(getattr(m, name) for m in (workspaces, jobs, runs, clusters, history) if hasattr(m, name))
    try:
        if name == "list_workspaces":
            return fn(), None
        workspace = workspaces.connect(arguments.get("workspace"))
    except workspaces.TargetError as exc:
        return {"error": str(exc)}, None
    result = fn(workspace, **{k: v for k, v in arguments.items() if k != "workspace"})
    # Every answer says where it came from, so a wrong workspace is noticed before a change.
    where = {"workspace": workspace.host, **({"workspace_id": workspace.id} if workspace.id else {})}
    return {**result, **where}, None


app = PlatformServer(
    title="Databricks",
    target="workspace",
    tools=schemas.TOOLS,
    instructions=Path(__file__).with_name("instructions.md").read_text(encoding="utf-8"),
    code="lakeward_databricks.tools.history",
    invoke=_invoke,
    search_examples="'why did a job fail' or 'undo a job change'",
    synonyms={"pipeline": "job", "workflow": "job", "rerun": "repair", "compute": "cluster", "stop": "terminate"},
)


def main() -> None:
    app.main()


if __name__ == "__main__":
    main()
