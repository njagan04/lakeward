"""Argument schemas that several tools share."""


def run_list_arguments(*statuses: str) -> dict:
    """The arguments every tool that lists runs has."""
    return {
        "status": {"type": "string", "enum": list(statuses), "description": "Only runs with this status."},
        "limit": {
            "type": "integer",
            "default": 100,
            "minimum": 1,
            "maximum": 1000,
            "description": "Newest first; `more` in the answer says when there are more.",
        },
    }
