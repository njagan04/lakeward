"""The tools as a client sees them. Each is implemented by the function of the same name in tools/."""

from mcp.types import Tool, ToolAnnotations

_WORKSPACE = {"workspace": {"type": "string", "description": "From list_workspaces; the default one if left out."}}
_REASON = {"reason": {"type": "string", "description": "Why, shown in the approval dialog."}}


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = (), **hints) -> Tool:
    """Reads by default; a tool that changes something says so in `hints` and requires a reason."""
    reads = not hints
    if not reads:
        properties, required = {**properties, **_REASON}, (*required, "reason")
        hints = {"destructiveHint": True, "idempotentHint": False, **hints}
    return Tool(
        name=name,
        description=description,
        inputSchema={"type": "object", "properties": {**_WORKSPACE, **properties}, "required": list(required)},
        annotations=ToolAnnotations(readOnlyHint=reads, openWorldHint=True, **hints),
    )


TOOLS = [
    Tool(
        name="list_workspaces",
        description="Every Databricks workspace the user has a login for: name, host and which is the default. Start here when no workspace is named.",
        inputSchema={"type": "object", "properties": {}},
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    _tool("whoami", "The Databricks user or service principal the calls run as.", {}),
]
