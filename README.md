# Data Platform MCP

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![MCP](https://img.shields.io/badge/MCP-compatible-6E56CF)](https://modelcontextprotocol.io/)

**Open Model Context Protocol servers that let AI assistants diagnose, repair and roll back data platform workloads, with a human approving every change.**

The servers speak standard MCP, so they work with any MCP client: Claude, GitHub Copilot in VS Code, Cursor, Windsurf, Cline, or your own agent.

## Platforms

| Platform | Server | Status | Docs |
|---|---|---|---|
| Azure Data Factory | `mcp_adf` | Available, 66 tools | [mcp_adf/README.md](mcp_adf/README.md) |
| Microsoft Fabric | `fabric-mcp` | Planned | |
| Databricks | `databricks-mcp` | Planned | |

Each platform is a separate server. Enable only the ones you use.

## Principles

- **Evidence before action.** Read run history, errors and real definitions before proposing a fix.
- **Human in the loop.** Every change carries a stated reason and needs your approval.
- **Reversible.** Every change is snapshotted first and can be undone.
- **Audited.** Every tool call is logged, without credentials.

## Quick start

Each server runs as a local stdio process that your MCP client launches. Setup steps are in each platform's README, starting with [Azure Data Factory](mcp_adf/README.md#quick-start).

Where each client keeps its MCP config:

| Client | Config location |
|---|---|
| Claude Desktop | `claude_desktop_config.json` |
| Claude Code | `claude mcp add`, or `.mcp.json` in a project |
| Cursor | `~/.cursor/mcp.json` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel > Configure |
| VS Code (GitHub Copilot) | `.vscode/mcp.json`, with a top-level `"servers"` key instead of `"mcpServers"` |

## Repository layout

```text
mcp_adf/         Azure Data Factory server
```

## Roadmap

- [x] Azure Data Factory server
- [ ] Packaging with uv (`uvx` install), read-only mode
- [ ] Microsoft Fabric server
- [ ] Databricks server
- [ ] Optional guardrail using a local embedding model

## Contributing

Issues and pull requests are welcome. For a new platform or a large change, please open an issue first.

## Security

Report vulnerabilities through GitHub's private vulnerability reporting (Security tab > Report a vulnerability), not in public issues.
