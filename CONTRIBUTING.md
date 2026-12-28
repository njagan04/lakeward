# Contributing

Issues and pull requests are welcome. For a new platform or a large change, please open an issue first so we can agree on the design.

## Development

```bash
uv sync --all-packages
uv run python -m unittest discover -s tests
uv run python -m unittest discover -s packages/core/tests
uv run python -m unittest discover -s packages/adf/tests
uv run python -m unittest discover -s packages/databricks/tests
uv run ruff check .
uv run ruff format --check .
```

Open pull requests against `dev`, not `main`: `main` holds what is released. Keep them small and focused, with a clear commit message saying what changed and why.

## The server contract

Every platform server in this repository (Azure Data Factory today; Databricks, Microsoft Fabric, Azure Synapse, dbt and others next) follows the same rules. They are what make the servers safe to point at real platforms, and what users can rely on whichever server they install.

| Rule | What it means |
|---|---|
| Zero-config start | The server starts with no environment variables. Missing context (which workspace, which factory) is a tool error that tells the assistant what to call, never a crash. |
| Ambient login | Authenticate with the platform SDK's own credential chain: Azure `DefaultAzureCredential` (ADF, Synapse, Fabric), Databricks unified auth (`~/.databrickscfg`, `DATABRICKS_*`), dbt's standard tokens and profiles. No custom credential variables. Credentials are never tool arguments. |
| Per-call target, with discovery | Every tool takes the platform's target as optional arguments (ADF: `factory_name`; Databricks, Fabric, Synapse: workspace). Each server ships a read-only `list_<targets>` discovery tool. Environment variables may set defaults, never requirements. |
| Read-only by default | Mutating tools are hidden and rejected unless the server is started with `--allow-writes` or `<PLATFORM>_MCP_ALLOW_WRITES=1`. `--read-only` / `<PLATFORM>_MCP_READ_ONLY=1` forces read-only and wins over both. |
| Safe writes | Mutating tools require a `reason`, carry MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`), snapshot the current definition before changing it, and offer undo, redo and rollback. |
| Transports | stdio by default. `--transport http` serves Streamable HTTP for self-hosting: one service identity per deployment, bearer token required, loopback unless `--behind-tls-proxy`, `Host`/`Origin` allow-list. |
| Audit | One JSON line per tool call under `<PLATFORM>_MCP_HOME` (default `~/.lakeward/<platform>`), never including credentials. |
| Instructions | Each server ships an `instructions.md`, sent to the client on connect: pick the target, diagnose, propose, approve, apply, verify, undo. |
| Packaging | One package per platform (`packages/<platform>/`, published as `lakeward-<platform>`), one console script of the same name in its `pyproject.toml`, and its own `README.md` with install, configuration, safety and a full tool reference. |

## Adding a platform

1. Open an issue describing the platform, the target it works on, and the first tools.
2. Create `packages/<platform>/` following the layout of `packages/adf/` (`pyproject.toml`, `README.md`, `lakeward_<platform>/`, `tests/`). The tests need no cloud access.
3. Add its tests to the CI and release workflows, and the package to the `publish` job in `release.yml`.
4. Add a row to the platforms table in the root `README.md`.

Code shared by every server lives in `packages/core/` (`lakeward-core`): the server itself with its read-only filter, the audit log, checkpoints, tool search and HTTP mode. A platform calls `state.use("<platform>")` in its `__init__.py` and hands a `PlatformServer` its tools, instructions and the function that runs a tool; see `packages/adf/lakeward_adf/server.py`.

## Security

Please report vulnerabilities through GitHub's private vulnerability reporting (Security tab > Report a vulnerability), not in public issues.
