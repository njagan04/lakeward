from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="list_integration_runtimes",
        description="Every integration runtime defined in the factory: name and type (SelfHosted, Azure, Azure-SSIS).",
        inputSchema={"type": "object", "properties": {}, "required": []},
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_integration_runtime_status",
        description=(
            "An integration runtime's state (Azure, self-hosted and Azure-SSIS). For a self-hosted one also its "
            "machines (nodes): online or offline, version, last connection. Use for connection and gateway "
            "failures, and before and after start_integration_runtime or stop_integration_runtime."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "integration_runtime_name": {"type": "string"},
            },
            "required": ["integration_runtime_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="start_integration_runtime",
        description="Start a stopped Azure-SSIS (managed) integration runtime. Not for self-hosted IRs (no remote start). Returns at once; starting takes minutes, so follow it with get_integration_runtime_status.",
        inputSchema={
            "type": "object",
            "properties": {
                "integration_runtime_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this fix was chosen — shown to the user in the approval dialog.",
                },
            },
            "required": ["integration_runtime_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="stop_integration_runtime",
        description="Stop a running Azure-SSIS (managed) integration runtime, e.g. to stop paying for it. SSIS packages running on it are cut off, and pipelines that need it fail until it is started again. Not for self-hosted IRs. Returns at once; follow it with get_integration_runtime_status.",
        inputSchema={
            "type": "object",
            "properties": {
                "integration_runtime_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why it is being stopped — shown to the user in the approval dialog.",
                },
            },
            "required": ["integration_runtime_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    ),
]
