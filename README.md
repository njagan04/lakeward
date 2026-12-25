# Lakeward

<!-- mcp-name: io.github.njagan04/lakeward-adf -->

[![CI](https://github.com/njagan04/lakeward/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/njagan04/lakeward/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/lakeward)](https://pypi.org/project/lakeward/) [![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![MCP](https://img.shields.io/badge/MCP-compatible-6E56CF)](https://modelcontextprotocol.io/) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/njagan04/lakeward/badge)](https://scorecard.dev/viewer/?uri=github.com/njagan04/lakeward)

**Open MCP servers that let AI assistants diagnose, repair and roll back data platform workloads, with a human approving every change.**

They speak standard MCP, so they work with any MCP client: Claude, GitHub Copilot in VS Code, Cursor, Windsurf, Cline, or your own agent. They use the login you already have and need no configuration.

## Platforms

| Platform | Command | Status | Docs |
|---|---|---|---|
| Azure Data Factory | `lakeward-adf` | Available, 67 tools | [mcp_adf/README.md](mcp_adf/README.md) |
| Databricks | `lakeward-databricks` | Next | |
| Microsoft Fabric, Azure Synapse, dbt | | Planned | |

Each platform is a separate server. Enable only the ones you use.

## Why Lakeward

Other MCP servers for these platforms either only read, or write without a safety net. Lakeward writes safely:

- **Evidence before action.** Run history, errors and real definitions before any fix.
- **Human in the loop.** Every change carries a stated reason and needs your approval.
- **Reversible.** Every change is snapshotted first and can be undone.
- **Audited.** Every tool call is logged, without credentials.

Every server follows the same [server contract](CONTRIBUTING.md#the-server-contract).

## Quick start

[![Install in VS Code](https://img.shields.io/badge/VS_Code-Install_Lakeward_ADF-0098FF?logo=visualstudiocode&logoColor=white)](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522lakeward-adf%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522lakeward%2522%252C%2522lakeward-adf%2522%255D%257D) (one click; read-only until you add `--allow-writes` to its args)

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and your platform's normal login (for Azure Data Factory: `az login`). Add the server to your MCP client's config:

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

The server starts **read-only**: the assistant can diagnose but not change anything. Add `"--allow-writes"` to the args when you want it to be able to apply fixes, each one still approved by you, snapshotted and undoable. Each platform's README has its optional settings and full tool reference.

| Client | Where its MCP config lives |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Claude Code | `claude mcp add`, or `.mcp.json` in a project |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel > Configure |
| VS Code (GitHub Copilot) | `.vscode/mcp.json`, with a top-level `"servers"` key |

## Use it from your own chatbot or agent

**Same machine:** start the server as a process and talk MCP over stdio, with the official `mcp` SDK or any agent framework with MCP support (LangChain, OpenAI Agents SDK, Claude Agent SDK, Semantic Kernel):

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

server = StdioServerParameters(command="uvx", args=["--from", "lakeward", "lakeward-adf"])
async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
    await session.initialize()
    tools = await session.list_tools()  # give these to your model
    result = await session.call_tool("list_factories", {})
```

**Self-hosted, over HTTP:** run one server for a team's chatbot. It acts as one identity, its own Azure login (managed identity, service principal or `az login`), for every caller, so every request needs the deployment's token:

```bash
lakeward-adf --transport http                    # http://127.0.0.1:8765/mcp; token in ~/.lakeward/adf/http-token
lakeward-adf --transport http --host 0.0.0.0 --behind-tls-proxy --allowed-host mcp.example.com
```

```bash
claude mcp add --transport http adf http://127.0.0.1:8765/mcp --header "Authorization: Bearer <token>"
```

From Python, use `mcp.client.streamable_http.streamablehttp_client(url, headers={"Authorization": f"Bearer {token}"})`. It listens on localhost only; serving another address requires a TLS-terminating proxy in front (`--behind-tls-proxy`). Write tools still need `--allow-writes`.

## Roadmap

- [x] Azure Data Factory server: zero-config, read-only by default, one-line install
- [ ] Databricks server
- [ ] Microsoft Fabric, Azure Synapse and dbt servers
- [ ] PyPI release

## Contributing and security

Issues, discussions and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers the development setup and the server contract. To report a vulnerability, see [SECURITY.md](SECURITY.md).
What changed in each release: [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
