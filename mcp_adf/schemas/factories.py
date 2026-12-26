from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="list_factories",
        description="Every data factory the user's Azure login can reach: factory_name, resource_group, subscription_id, location, and `git` if it is connected to a repository. Call first when the user hasn't named a factory.",
        inputSchema={
            "type": "object",
            "properties": {
                "subscription_id": {
                    "type": "string",
                    "description": "Limit the search to one subscription. Omit to search all.",
                },
            },
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
]
