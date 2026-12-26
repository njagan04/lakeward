<!-- mcp-name: io.github.njagan04/lakeward-adf -->

<div align="center">

# Lakeward

**Ctrl+Z for your data pipelines.**

Open-source MCP servers that let any AI agent diagnose, fix and build on your data platform,<br>
with a snapshot before every change and your approval on every write.

[![CI](https://github.com/njagan04/lakeward/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/njagan04/lakeward/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/lakeward?color=8B5CF6)](https://pypi.org/project/lakeward/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-8B5CF6)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-server-8B5CF6)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/license-MIT-D7FF3A)](https://github.com/njagan04/lakeward/blob/dev/LICENSE)

<a href="https://github.com/user-attachments/assets/d13addd7-8b40-4e38-a19d-55f9320e0460"><img src="https://raw.githubusercontent.com/njagan04/lakeward/dev/.github/assets/lakeward-intro.webp" alt="Lakeward in 29 seconds: an outside edit breaks prod, the agent finds the real error, you approve the fix, and every change can be undone" width="860"></a>

[Install](#install) · [What it does](#what-it-does) · [How changes stay safe](#what-happens-when-it-changes-something) · [Tools](https://github.com/njagan04/lakeward/blob/dev/mcp_adf/README.md) · [Contributing](https://github.com/njagan04/lakeward/blob/dev/CONTRIBUTING.md)

</div>

## What it does

<table>
<tr>
<td width="50%" valign="top">

**🔌 Works with any MCP agent**<br>
Claude, GitHub Copilot, Cursor, Windsurf, Cline, your own agent or a local LLM. Runs locally over stdio, or self-hosted over HTTP for a team.

</td>
<td width="50%" valign="top">

**🔎 Straight into your data platform**<br>
Uses the login you already have, no keys or config. Reads run history, real errors and live definitions, follows nested pipelines to the step that actually failed, then fixes it and reruns from there. Builds new pipelines too.

</td>
</tr>
<tr>
<td valign="top">

**⏪ Undo with fingerprinted snapshots**<br>
The current definition is saved before every change, under its SHA-256 fingerprint, and checked again before any restore. Step `back`, `forward`, or `rollback` to a named state. Edits made outside Lakeward are kept too.

</td>
<td valign="top">

**✅ Nothing changes without you**<br>
Read-only by default. Every write needs a stated reason and your approval in your client, and every call lands in an audit log that never stores secrets.

</td>
</tr>
</table>

| Platform | Status |
|---|---|
| Azure Data Factory | **Available**, 49 tools |
| Databricks | Next |
| Microsoft Fabric, Azure Synapse, dbt | Planned |

## See it in a conversation

```text
You:        Why did nightly_load fail last night?
Assistant:  The Copy activity "stage_orders" failed: the sink table dbo.orders_stg
            has no column "region". The source added it on Tuesday.
            I can add a column mapping that drops it. Apply?
You:        Yes.
Assistant:  Done. Snapshot saved as "before-region-fix"; rollback_definition undoes it.
```

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and an Azure login (`az login` is enough). Then add this to your MCP client's config:

```json
{
  "mcpServers": {
    "adf": {
      "command": "uvx",
      "args": ["--from", "lakeward", "lakeward-adf"]
    }
  }
}
```

That's it: no keys, no config file. It uses whatever your Azure login can already reach. Prefer pip? `pip install lakeward`, then use `lakeward-adf` as the command.

It starts **read-only**. To let the assistant make changes, add `"--allow-writes"` to the args. You still approve each change, and each one needs a reason, which goes in the audit log.

In VS Code you can [install it in one click](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522lakeward-adf%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522lakeward%2522%252C%2522lakeward-adf%2522%255D%257D) instead.

Where the config goes:

| Client | Config |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Claude Code | `claude mcp add adf -- uvx --from lakeward lakeward-adf`, or `.mcp.json` in a project |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel, then Configure |
| VS Code (Copilot) | `.vscode/mcp.json`, under `"servers"` instead of `"mcpServers"` |

The [ADF README](https://github.com/njagan04/lakeward/blob/dev/mcp_adf/README.md) lists all 49 tools and the optional settings.

## What happens when it changes something

- It reads first: run history, the actual error, the live definition.
- Before writing, it saves the current definition, including edits someone made in ADF Studio in the meantime.
- `back_definition`, `forward_definition` and `rollback_definition` move through that history.
- If the factory is connected to Git, it says so first: a change to the live factory also has to go into the repository, or the next publish overwrites it.
- Every call goes into a local audit log: what was done and why, never secrets or data.

The rules every Lakeward server follows are written down in [CONTRIBUTING.md](https://github.com/njagan04/lakeward/blob/dev/CONTRIBUTING.md#the-server-contract).

## Using it from your own code

It's a normal MCP server, so any MCP client library can drive it over stdio:

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

server = StdioServerParameters(command="uvx", args=["--from", "lakeward", "lakeward-adf"])
async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
    await session.initialize()
    tools = await session.list_tools()
    result = await session.call_tool("list_factories", {})
```

To share one server with a team's chatbot, run it over HTTP. It then acts as its own Azure identity for every caller, so each request needs its token:

```bash
lakeward-adf --transport http   # http://127.0.0.1:8765/mcp, token in ~/.lakeward/adf/http-token
```

It only listens on localhost. To serve it on another address, put a TLS proxy in front and pass `--host`, `--allowed-host` and `--behind-tls-proxy`. Read [HTTP mode in SECURITY.md](https://github.com/njagan04/lakeward/blob/dev/SECURITY.md#http-mode) first: anyone with the token can do everything the server can.

## Contributing

Issues and pull requests are welcome; [CONTRIBUTING.md](https://github.com/njagan04/lakeward/blob/dev/CONTRIBUTING.md) has the setup. Security reports go through [SECURITY.md](https://github.com/njagan04/lakeward/blob/dev/SECURITY.md). Release notes are in [CHANGELOG.md](https://github.com/njagan04/lakeward/blob/dev/CHANGELOG.md).

MIT licensed.
