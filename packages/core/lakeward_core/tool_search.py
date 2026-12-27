"""
Optional tool search (--tool-search), for clients that load every tool into the model's
context. The client then sees three tools instead of all of them: find_tools returns the
best matches for a task, and run_read_tool / run_write_tool call one of them. Reads and
writes stay apart so that a client can still allow reads and ask before every write.

The ranking is plain keyword search (BM25). It returns a handful of tools and the calling
model picks from them, so no second model has to rerank.
"""

import math
import re
from collections import Counter

import jsonschema
from mcp.types import Tool, ToolAnnotations

FIND, RUN_READ, RUN_WRITE = "find_tools", "run_read_tool", "run_write_tool"
_MATCHES = 8

# Words people use for a task that the tools' own names and descriptions don't contain, to the
# word they do contain (as _words shortens it).
_SYNONYMS = {
    "again": "rerun",
    "retry": "rerun",
    "restart": "rerun",
    "revert": "undo",
    "pause": "stop",
    "resume": "start",
    "kill": "cancel",
    "abort": "cancel",
    "edit": "update",
    "change": "update",
    "modify": "update",
    "fix": "update",
    "add": "create",
    "new": "create",
    "broken": "error",
    "version": "snapshot",
    "connection": "link",
}
_FILLER = set("a an and at be by can do does for from how i in is it me my of on or our show that the this to was what which why with you".split())  # fmt: skip

INSTRUCTIONS = """TOOLS ARE SEARCHED, NOT LISTED. Every tool named below is reached through three:
call find_tools with a few words about the task, then run the match you picked with
run_read_tool or run_write_tool, as its run_with says. Search again for each new kind of step.

"""


def _runner(tool: Tool) -> str:
    return RUN_READ if tool.annotations.readOnlyHint else RUN_WRITE


def _run_schema(what: str) -> dict:
    return {
        "type": "object",
        "properties": {
            "tool_name": {"type": "string", "description": f"A {what} tool from find_tools."},
            "arguments": {"type": "object", "description": "That tool's own arguments, by its inputSchema."},
        },
        "required": ["tool_name", "arguments"],
    }


def _find(title: str, examples: str) -> Tool:
    return Tool(
        name=FIND,
        description=f"Search this server's {title} tools by task, e.g. {examples}. Returns the best matches with their arguments. Call this first.",
        inputSchema={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "The task in a few words, or a tool's name."}},
            "required": ["query"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )


def _run_read(target: str) -> Tool:
    return Tool(
        name=RUN_READ,
        description=f"Run a tool from find_tools that only reads. Refuses tools that change the {target}.",
        inputSchema=_run_schema("read-only"),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )


def _run_write(target: str) -> Tool:
    return Tool(
        name=RUN_WRITE,
        description=f"Run a tool from find_tools that changes the {target} (create, update, undo, rerun, cancel, start, stop).",
        inputSchema=_run_schema("changing"),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    )


def listed(tools: list[Tool], title: str, target: str, examples: str) -> list[Tool]:
    """What the client sees instead of `tools`; no write runner when they are all read-only."""
    writes = any(not t.annotations.readOnlyHint for t in tools)
    return [_find(title, examples), _run_read(target)] + [_run_write(target)] * writes


def _words(text: str) -> list[str]:
    words = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in _FILLER:
            continue
        if len(word) > 4:  # failed, failing, fails -> fail; histories -> history
            word = re.sub(r"ies$", "y", word) if word.endswith("ies") else re.sub(r"(ing|ed|s)$", "", word)
        words.append(word)
    return words


def _tool_words(tool: Tool) -> Counter:
    properties = tool.inputSchema.get("properties", {})
    values = [str(v) for p in properties.values() for v in p.get("enum", [])]
    return Counter(_words(" ".join([*[tool.name] * 3, tool.description or "", *properties, *values]).replace("_", " ")))


def find(tools: list[Tool], query: str, synonyms: dict[str, str]) -> dict:
    """The tools that match `query` best, best first, with what a caller needs to run them.
    `synonyms` are the platform's own, next to the ones every platform shares."""
    synonyms = {**_SYNONYMS, **synonyms}
    docs = {t.name: _tool_words(t) for t in tools}
    average = sum(d.total() for d in docs.values()) / len(docs)
    wanted = set(_words(query.replace("_", " ")))
    wanted |= {synonyms[w] for w in wanted if w in synonyms}

    def score(tool: Tool) -> float:
        if query.strip() == tool.name:
            return math.inf
        doc, total = docs[tool.name], 0.0
        for word in wanted & doc.keys():
            having = sum(word in d for d in docs.values())
            rarity = math.log(1 + (len(docs) - having + 0.5) / (having + 0.5))
            total += rarity * doc[word] * 2.2 / (doc[word] + 1.2 * (0.25 + 0.75 * doc.total() / average))
        return total

    scores = {t.name: score(t) for t in tools}
    best = sorted((t for t in tools if scores[t.name] > 0), key=lambda t: -scores[t.name])[:_MATCHES]
    if not best:
        return {"tools": [], "note": "Nothing matched. Try other words, or one of these names.", "names": [*scores]}
    return {
        "tools": [
            {"tool_name": t.name, "run_with": _runner(t), "description": t.description, "inputSchema": t.inputSchema}
            for t in best
        ]
    }


def unwrap(runner: str, arguments: dict, tools: dict[str, Tool]) -> tuple[str, dict]:
    """The tool a runner call is for and its arguments, checked as if the client had called it directly."""
    if runner not in (RUN_READ, RUN_WRITE):
        raise ValueError(f"Call {runner} through run_read_tool or run_write_tool; find_tools says which.")
    name, inner = arguments["tool_name"], arguments["arguments"]
    if name not in tools:
        raise ValueError(f"Unknown tool: {name}. Call find_tools.")
    if runner != _runner(tools[name]):
        raise ValueError(f"{name} must be run with {_runner(tools[name])}, not {runner}.")
    try:
        jsonschema.validate(inner, tools[name].inputSchema)
    except jsonschema.ValidationError as exc:
        raise ValueError(f"Input validation error for {name}: {exc.message}") from None
    return name, inner
