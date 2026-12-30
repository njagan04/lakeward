<div align="center">

<h1>
<picture>
<source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/njagan04/lakeward/main/.github/assets/logo-dark.svg">
<img src="https://raw.githubusercontent.com/njagan04/lakeward/main/.github/assets/logo-light.svg" alt="Lakeward" width="380">
</picture>
</h1>

**Ctrl+Z for your data pipelines.**

Open-source MCP servers that let any AI agent diagnose, fix and build on your data platform,<br>
with a snapshot before every change and your approval on every write.

[![CI](https://github.com/njagan04/lakeward/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/njagan04/lakeward/actions/workflows/ci.yml)
[![PyPI: lakeward-adf](https://img.shields.io/pypi/v/lakeward-adf?label=lakeward-adf&color=1F5FBF)](https://pypi.org/project/lakeward-adf/)
[![PyPI: lakeward-databricks](https://img.shields.io/pypi/v/lakeward-databricks?label=lakeward-databricks&color=1F5FBF)](https://pypi.org/project/lakeward-databricks/)
[![Lakeward on Glama](https://glama.ai/mcp/servers/njagan04/lakeward/badges/score.svg)](https://glama.ai/mcp/servers/njagan04/lakeward)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-1F5FBF)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-server-1F5FBF)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/license-MIT-1F5FBF)](https://github.com/njagan04/lakeward/blob/main/LICENSE)

<img src="https://raw.githubusercontent.com/njagan04/lakeward/main/.github/assets/lakeward-intro.webp" alt="Lakeward in 36 seconds: an outside edit breaks prod, the agent finds the real error, you approve the fix, and every change can be undone" width="860">

[Install](#install) · [What it does](#what-it-does) · [How changes stay safe](#what-happens-when-it-changes-something) · Tools: [ADF](https://github.com/njagan04/lakeward/blob/main/packages/adf/README.md), [Databricks](https://github.com/njagan04/lakeward/blob/main/packages/databricks/README.md) · [Changelog](https://github.com/njagan04/lakeward/blob/main/CHANGELOG.md)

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
| Databricks | **New**, 24 tools for jobs, runs and clusters. Tested on Azure Databricks |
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

Each platform is its own package, so you install only what you use. You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and a login to the platform:

| Platform | Package | Log in with |
|---|---|---|
| Azure Data Factory | `lakeward-adf` | `az login` |
| Databricks | `lakeward-databricks` | `databricks auth login --host <workspace URL>` |

Then add the ones you want to your MCP client's config:

```json
{
  "mcpServers": {
    "adf": {
      "command": "uvx",
      "args": ["lakeward-adf"]
    },
    "databricks": {
      "command": "uvx",
      "args": ["lakeward-databricks"]
    }
  }
}
```

That's it: no keys, no config file. It uses whatever your login can already reach. Prefer pip? `pip install lakeward-adf`, then use `lakeward-adf` as the command.

It starts **read-only**. To let the assistant make changes, add `"--allow-writes"` to the args. You still approve each change, and each one needs a reason, which goes in the audit log.

In VS Code you can [install the ADF server in one click](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522lakeward-adf%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522lakeward-adf%2522%255D%257D) instead.

Where the config goes:

| Client | Config |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Claude Code | `claude mcp add adf -- uvx lakeward-adf`, `claude mcp add databricks -- uvx lakeward-databricks`, or `.mcp.json` in a project |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel, then Configure |
| VS Code (Copilot) | `.vscode/mcp.json`, under `"servers"` instead of `"mcpServers"` |

The [ADF README](https://github.com/njagan04/lakeward/blob/main/packages/adf/README.md) and the [Databricks README](https://github.com/njagan04/lakeward/blob/main/packages/databricks/README.md) list all their tools and optional settings.

You can also browse the tools and see the quality score on [Glama](https://glama.ai/mcp/servers/njagan04/lakeward).

## What happens when it changes something

- It reads first: run history, the actual error, the live definition.
- Before writing, it saves the current definition, including edits someone made in ADF Studio in the meantime.
- `back_definition`, `forward_definition` and `rollback_definition` move through that history.
- If the factory is connected to Git, it says so first: a change to the live factory also has to go into the repository, or the next publish overwrites it.
- Every call goes into a local audit log: what was done and why, never secrets or data.

## Using it from your own code

It's a normal MCP server, so any MCP client library can drive it over stdio:

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

server = StdioServerParameters(command="uvx", args=["lakeward-adf"])
async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
    await session.initialize()
    tools = await session.list_tools()
    result = await session.call_tool("list_factories", {})
```

To share one server with a team's chatbot, run it over HTTP. It then acts as its own Azure identity for every caller, so each request needs its token:

```bash
lakeward-adf --transport http   # http://127.0.0.1:8765/mcp, token in ~/.lakeward/adf/http-token
```

It only listens on localhost. To serve it on another address, put a TLS proxy in front and pass `--host`, `--allowed-host` and `--behind-tls-proxy`. Read [HTTP mode in SECURITY.md](https://github.com/njagan04/lakeward/blob/main/SECURITY.md#http-mode) first: anyone with the token can do everything the server can.
