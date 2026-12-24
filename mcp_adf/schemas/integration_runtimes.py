from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="get_integration_runtime_status",
        description=(
            "Get an integration runtime's state (works for Azure, self-hosted, and Azure-SSIS IR types). "
            "Use this before start_integration_runtime to check whether starting it is even applicable."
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
        description="Start a stopped Azure-SSIS (managed) integration runtime. Not for self-hosted IRs (no remote start). Check get_integration_runtime_status first.",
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
]
