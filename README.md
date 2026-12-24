# Lakeward

[![CI](https://github.com/njagan04/lakeward/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/njagan04/lakeward/actions/workflows/ci.yml) [![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![MCP](https://img.shields.io/badge/MCP-compatible-6E56CF)](https://modelcontextprotocol.io/) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/njagan04/lakeward/badge)](https://scorecard.dev/viewer/?uri=github.com/njagan04/lakeward)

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

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and your platform's normal login (for Azure Data Factory: `az login`). Add the server to your MCP client's config:

```json
{
  "mcpServers": {
    "adf": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/njagan04/lakeward", "lakeward-adf"]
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

## Roadmap

- [x] Azure Data Factory server: zero-config, read-only by default, one-line install
- [ ] Databricks server
- [ ] Microsoft Fabric, Azure Synapse and dbt servers
- [ ] PyPI release

## Contributing and security

Issues, discussions and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers the development setup and the server contract. To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
