# Lakeward

<!-- mcp-name: io.github.njagan04/lakeward-adf -->

[![CI](https://github.com/njagan04/lakeward/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/njagan04/lakeward/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/lakeward)](https://pypi.org/project/lakeward/) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

MCP servers for data platforms. Point your AI assistant at a failed pipeline and it can find out why, propose a fix, and apply it once you approve. Every change is snapshotted first, so any of them can be undone.

Azure Data Factory works today. Databricks is next, then Fabric, Synapse and dbt.

```text
You:        Why did nightly_load fail last night?
Assistant:  The Copy activity "stage_orders" failed: the sink table dbo.orders_stg
            has no column "region". The source added it on Tuesday.
            I can add a column mapping that drops it. Apply?
You:        Yes.
Assistant:  Done. Snapshot saved as "before-region-fix"; rollback_pipeline_definition undoes it.
```

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and an Azure login (`az login` is enough). Then add this to your MCP client's config:

```json
{
  "mcpServers": {
    "adf": {
      "command": "uvx",
      "args": ["lakeward", "adf"]
    }
  }
}
```

That's it: no keys, no config file. It uses whatever your Azure login can already reach.

It starts **read-only**. To let the assistant make changes, add `"--allow-writes"` to the args. You still approve each change, and each one needs a reason, which goes in the audit log.

In VS Code you can [install it in one click](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522lakeward-adf%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522lakeward%2522%252C%2522lakeward-adf%2522%255D%257D) instead.

Where the config goes:

| Client | Config |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Claude Code | `claude mcp add adf -- uvx lakeward adf`, or `.mcp.json` in a project |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel, then Configure |
| VS Code (Copilot) | `.vscode/mcp.json`, under `"servers"` instead of `"mcpServers"` |

The [ADF README](mcp_adf/README.md) lists all 67 tools and the optional settings.

## What happens when it changes something

- It reads first: run history, the actual error, the live definition.
- Before writing, it saves the current definition, including edits someone made in ADF Studio in the meantime.
- `back_*`, `forward_*` and `rollback_*` move through that history.
- Every call goes into a local audit log: what was done and why, never secrets or data.

The rules every Lakeward server follows are written down in [CONTRIBUTING.md](CONTRIBUTING.md#the-server-contract).

## Using it from your own code

It's a normal MCP server, so any MCP client library can drive it over stdio:

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

server = StdioServerParameters(command="uvx", args=["lakeward", "adf"])
async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
    await session.initialize()
    tools = await session.list_tools()
    result = await session.call_tool("list_factories", {})
```

To share one server with a team's chatbot, run it over HTTP. It then acts as its own Azure identity for every caller, so each request needs its token:

```bash
lakeward adf --transport http   # http://127.0.0.1:8765/mcp, token in ~/.lakeward/adf/http-token
```

It only listens on localhost. To serve it on another address, put a TLS proxy in front and pass `--host`, `--allowed-host` and `--behind-tls-proxy`.

## Contributing

Issues and pull requests are welcome; [CONTRIBUTING.md](CONTRIBUTING.md) has the setup. Security reports go through [SECURITY.md](SECURITY.md). Release notes are in [CHANGELOG.md](CHANGELOG.md).

MIT licensed.
