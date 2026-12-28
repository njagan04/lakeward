<!-- mcp-name: io.github.njagan04/lakeward-adf -->

# Azure Data Factory MCP server

Server `lakeward-adf` · 49 tools · [back to overview](https://github.com/njagan04/lakeward#readme)

Gives an MCP client operational access to every Azure Data Factory your Azure login can reach. No configuration needed: the assistant finds your factories with `list_factories` and picks one per call. Point it at a failing pipeline and the assistant finds the root cause from run history, activity errors and the real pipeline, dataset, linked service and data flow definitions, proposes a fix, applies it after you approve, verifies the result, and rolls back if the fix did not work.

## Contents

- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Safety](#safety)
- [Permissions](#permissions)
- [Example prompts](#example-prompts)
- [Tool reference](#tool-reference)
- [Module layout](#module-layout)

## How it works

1. **Diagnose.** Find the failing activity, read its input and output, and read the configuration behind it.
2. **Propose.** State the root cause, the fix, the tools that will apply it and how it will be verified.
3. **Approve and apply.** One change at a time, each shown with its reason before it runs.
4. **Verify.** Re-run and check the real outcome.
5. **Undo if needed.** Step back to the previous checkpoint; history is never deleted.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and an Azure login with access to your factories (see [Permissions](#permissions) for the roles it needs).

```bash
az login
```

```json
{
  "mcpServers": {
    "adf": {
      "command": "uvx",
      "args": ["lakeward-adf"]
    }
  }
}
```

Claude Code:

```bash
claude mcp add adf -- uvx lakeward-adf
```

Then ask, for example, "List my data factories" or "Why did `daily_sales_load` fail in `my-factory`?". The server starts read-only (26 tools that only read); add `--allow-writes` to the args to also expose the tools that change the factory. From a local clone, use `"command": "uv", "args": ["run", "--directory", "/path/to/lakeward", "lakeward-adf"]`.

## Configuration

Nothing is required. Authentication uses [`DefaultAzureCredential`](https://learn.microsoft.com/python/api/azure-identity/azure.identity.defaultazurecredential): Azure CLI or `azd` login, VS Code, managed identity, or a service principal via the standard `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` variables.

Every tool that works on a factory accepts optional `factory_name`, `resource_group` and `subscription_id`. If the subscription or resource group is omitted, the server looks the factory up: in the subscription you pass, or else first in `AZURE_SUBSCRIPTION_ID` or your Azure CLI default, then in every other one your login can see. These optional settings are read from the environment the MCP client sets (no `.env` file is loaded):

| Variable / flag | Description |
|---|---|
| `ADF_FACTORY_NAME`, `ADF_RESOURCE_GROUP` | Default factory when a call names none |
| `AZURE_SUBSCRIPTION_ID` | Subscription to look in first |
| `--allow-writes` or `ADF_MCP_ALLOW_WRITES=1` | Also expose the tools that change the factory. Off by default |
| `--read-only` or `ADF_MCP_READ_ONLY=1` | Force read-only even if writes are allowed elsewhere |
| `--tool-search` or `ADF_MCP_TOOL_SEARCH=1` | List three search tools instead of all of them. Off by default, see [Tool search](#tool-search) |
| `ADF_MCP_HOME` | Directory for the audit log and rollback snapshots. Default `~/.lakeward/adf` |
| `--transport http` | Serve MCP over HTTP at `/mcp` instead of stdio (self-hosting). See the [root README](../README.md#using-it-from-your-own-code) |
| `--host`, `--port` | HTTP address, default `127.0.0.1:8765`. A non-local host needs `--behind-tls-proxy` |
| `--allowed-host HOST[:PORT]` | Extra `Host` name to accept, e.g. the public name behind a proxy (repeatable) |
| `ADF_MCP_HTTP_TOKEN` | Bearer token for HTTP mode (32+ characters). Otherwise one is created in `ADF_MCP_HOME/http-token`, readable only by you |

The old `ADF_TENANT_ID`, `ADF_CLIENT_ID`, `ADF_CLIENT_SECRET` and `ADF_SUBSCRIPTION_ID` variables are no longer read; the server refuses to start while they are set and names the `AZURE_*` variable to use instead.

### Tool search

With writes on, the server lists 49 tools, and some clients load all of them into the model's context. Many clients search tools themselves (Claude Code does by default): leave this off for them. For the others, `--tool-search` makes the server do it. The model then sees three tools:

| Tool | What it does |
|---|---|
| `find_tools` | Returns the best matches for a task, with their arguments. The model picks one |
| `run_read_tool` | Runs a tool that only reads |
| `run_write_tool` | Runs a tool that changes the factory. Missing while the server is read-only |

Reads and writes stay separate, so allow `run_read_tool` and ask every time for `run_write_tool`. The approval then shows the real tool as an argument, not as the tool's name, so a rule can't allow just one write tool. The read-only default, required reasons, snapshots and the audit log work the same.

## Safety

| Control | What it does |
|---|---|
| Approval | Mutating tools carry MCP annotations (`readOnlyHint`, `destructiveHint`) and require a `reason`, which clients show when asking you to approve. |
| Your identity only | Credentials come only from your Azure login, never from tool arguments. The assistant can reach exactly what your Azure RBAC allows, and names the target factory in every proposed change. |
| Snapshots | Before a definition is changed, the current one is stored in `ADF_MCP_HOME`. `back_definition`, `forward_definition` and `rollback_definition` move through that history. |
| Git-connected factories | Lakeward changes the live factory, not the repository, so ADF Studio's next publish can overwrite a change. When a factory is connected to Git, every definition it reads or changes comes with that warning, so the assistant can tell you before you approve. |
| Audit log | One JSON line per tool call: tool, target, reason, outcome and timing. Definitions are recorded only as a fingerprint (the content is in the snapshot), errors only as type and code, and anything left is redacted, so secrets never reach the log. |
| Read-only by default | Write tools are hidden and rejected until the server is started with `--allow-writes`. `--read-only` forces read-only in any case. |

Recommended client settings: always allow read-only tools (`list_*`, `get_*`); ask every time for mutating tools (`create_*`, `update_*`, `rerun_*`, `cancel_*`, `start_*`, `stop_*`, `back_definition`, `forward_definition`, `rollback_definition`).

Credential expiry, permission errors and platform outages are reported, never "fixed" by the assistant.

The workflow instructions in [`instructions.md`](https://github.com/njagan04/lakeward/blob/main/packages/adf/lakeward_adf/instructions.md) are sent to the client on connect.

## Permissions

Grant the identity the server runs as the smallest role that covers what you use, scoped to the data factory (or its resource group). Permission names are from Microsoft's [Microsoft.DataFactory operations list](https://learn.microsoft.com/en-us/azure/role-based-access-control/permissions/analytics).

| Use | Smallest role |
|---|---|
| Read-only (diagnose; the default) | The custom role below, or [Reader](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/general#reader) |
| Full use (apply fixes, rerun, roll back) | [Data Factory Contributor](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/analytics#data-factory-contributor) (`Microsoft.DataFactory/factories/*`) |

**What each group of tools needs** (all under `Microsoft.DataFactory/factories/`):

| Tools | Permissions |
|---|---|
| `list_factories` (lists only factories the login can see), and every tool to look up its factory | `Microsoft.DataFactory/factories/read` |
| Tools that list or get definitions | `<kind>/read` |
| `get_pipeline_run_status` | `pipelineruns/read` |
| `get_pipeline_run_history`, `list_pipeline_runs` | `querypipelineruns/action` |
| `get_activity_run_history`, `get_activity_run_error` | `querypipelineruns/action`, `pipelineruns/queryactivityruns/action` |
| `list_activity_runs`, `get_activity_run_io` | `pipelineruns/queryactivityruns/action` |
| `get_trigger_run_history` | `querytriggerruns/action` |
| `create_*`, `update_*_definition` | `<kind>/read`, `<kind>/write` |
| `back_definition`, `forward_definition`, `rollback_definition` | `<kind>/read`, `<kind>/write`, and `<kind>/delete` when the target predates the resource |
| `rerun_pipeline` · `cancel_pipeline_run` | `pipelines/createrun/action`, `pipelineruns/read` · `pipelineruns/cancel/action` |
| `start_trigger`, `stop_trigger` | `triggers/start/action`, `triggers/stop/action`, `triggers/read` |
| `rerun_trigger_run`, `cancel_trigger_run` | `triggers/triggerruns/rerun/action`, `triggers/triggerruns/cancel/action` |
| `list_integration_runtimes` · `get_integration_runtime_status` | `integrationruntimes/read` · `integrationruntimes/getstatus/read` |
| `start_integration_runtime`, `stop_integration_runtime` | `integrationruntimes/start/action`, `integrationruntimes/stop/action`, `integrationruntimes/getstatus/read` |
| `list_snapshots` | nothing more (reads local files) |

`<kind>` is `pipelines`, `triggers`, `datasets`, `linkedServices`, `dataflows` or `globalParameters`.

**Reader and run history.** Microsoft's [roles guide](https://learn.microsoft.com/en-us/azure/data-factory/concepts-roles-permissions) says Reader is enough to view and monitor a factory. Strictly, though, the run queries are `/action` permissions, which Reader's `*/read` does not list. If the run-history tools return an authorization error under Reader, use this custom role. It is read-only, and every read tool works with it:

```json
{
  "Name": "Lakeward ADF Reader",
  "Description": "Read a data factory and query its runs. No changes.",
  "Actions": [
    "*/read",
    "Microsoft.DataFactory/factories/querypipelineruns/action",
    "Microsoft.DataFactory/factories/pipelineruns/queryactivityruns/action",
    "Microsoft.DataFactory/factories/querytriggerruns/action"
  ],
  "NotActions": [],
  "AssignableScopes": ["/subscriptions/<subscription-id>"]
}
```

Create it with `az role definition create --role-definition @lakeward-adf-reader.json`, then assign it on the factory.

## Example prompts

- "Why did the `daily_sales_load` pipeline fail last night?"
- "Show every failed run in the last 24 hours, grouped by error."
- "The copy activity keeps timing out. Find the cause and propose a fix."
- "Undo the change we just made to the `customers` dataset."

## Tool reference

49 tools by resource type. **Read-only** tools cannot change anything. **Mutating** tools require a `reason` and trigger an approval prompt.

<details open>
<summary><strong>Discovery</strong> (1 tool)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_factories` | read-only | Every factory your Azure login can reach, with resource group, subscription and location. Start here when no factory is named. |

</details>

<details open>
<summary><strong>Pipelines</strong> (14 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_pipelines` | read-only | List all pipeline names in the factory. |
| `get_pipeline_definition` | read-only | Activity graph (names/types/ExecutePipeline refs) only — no timeout/query/dataset detail. |
| `get_pipeline_definition_raw` | read-only | Full definition — typeProperties, queries, dataset/linked-service refs, timeout/retry policy. The evidence tool for diagnosis, and the editable input to `update_pipeline_definition`. |
| `get_pipeline_run_status` | read-only | One run's current status and the parameters it ran with. Check it before a rerun. |
| `get_pipeline_run_history` | read-only | Recent runs for **one** pipeline, optionally with one status. |
| `list_pipeline_runs` | read-only | Recent runs across **the whole factory** in a time window, optionally with one status — matches ADF Studio's Monitor tab ("failed, last 24 hours"). |
| `get_activity_run_history` | read-only | Aggregated failure counts/last error code per activity across recent runs. |
| `get_activity_run_error` | read-only | Error detail for the failed run behind a failure event: the run that ended closest to `event_timestamp`. Usually the diagnosis starting point. |
| `list_activity_runs` | read-only | Every activity in one specific run (name/type/status/timing/activity_run_id), no input/output payload. |
| `get_activity_run_io` | read-only | Full resolved input/output payload for one specific activity run. |
| `create_pipeline` | mutating | Create a brand-new pipeline; fails if the name already exists. |
| `update_pipeline_definition` | mutating | Overwrite a pipeline's full definition to apply a fix. |
| `rerun_pipeline` | mutating | Repeat a failed run with its own parameters, from the start or from the failed activity, or start a fresh run with given parameters. |
| `cancel_pipeline_run` | mutating | Cancel a running/hung run. |

The tools that list runs return the newest 100 (`limit` goes up to 1,000) and say when there are more.

</details>

<details>
<summary><strong>Triggers</strong> (9 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_triggers` | read-only | Factory-wide sweep — every trigger's name, type, runtime state. |
| `get_trigger` | read-only | One trigger's runtime state (Started/Stopped/Disabled) and full definition, the editable input to `update_trigger_definition`. |
| `get_trigger_run_history` | read-only | Trigger-run history — needed for tumbling-window/event triggers, where the trigger run (not the pipeline run it invokes) is the unit that fails/reruns/cancels. |
| `create_trigger` | mutating | Create a brand-new trigger (e.g. a ScheduleTrigger); fails if the name already exists. Created Stopped. |
| `update_trigger_definition` | mutating | Overwrite a trigger's full definition to apply a fix (e.g. correct a schedule). |
| `start_trigger` | mutating | Start a stopped/disabled trigger. |
| `stop_trigger` | mutating | Stop a running trigger. |
| `rerun_trigger_run` | mutating | Rerun a specific trigger run (tumbling-window/event triggers `rerun_pipeline` can't reach). |
| `cancel_trigger_run` | mutating | Cancel a specific in-progress trigger run. |

</details>

<details>
<summary><strong>Linked services</strong> (5 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_linked_services` | read-only | Factory-wide sweep of linked services. |
| `get_linked_service` | read-only | Name and type only — no connection details. |
| `get_linked_service_definition_raw` | read-only | Full definition including the real host/port/connection string. Diagnosis tool for network/config failures, and the editable input to `update_linked_service_definition`. |
| `create_linked_service` | mutating | Create a brand-new linked service; fails if the name already exists. |
| `update_linked_service_definition` | mutating | Overwrite a linked service's full definition (e.g. fix a wrong host/port). |

</details>

<details>
<summary><strong>Datasets</strong> (4 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_datasets` | read-only | Factory-wide sweep — name, type, backing linked service. |
| `get_dataset_definition_raw` | read-only | Full definition (schema, structure, linked-service ref, parameters) — the evidence for schema-drift diagnosis, and the editable input to `update_dataset_definition`. |
| `create_dataset` | mutating | Create a brand-new dataset; fails if the name already exists. |
| `update_dataset_definition` | mutating | Overwrite a dataset's full definition (e.g. correct a drifted schema). |

</details>

<details>
<summary><strong>Data flows</strong> (4 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_data_flows` | read-only | Factory-wide sweep — name and type (e.g. MappingDataFlow) for each. |
| `get_data_flow_definition` | read-only | Full Mapping Data Flow definition (sources, sinks, transformation script) — the only way to see inside the transformation graph itself. |
| `create_data_flow` | mutating | Create a brand-new data flow; fails if the name already exists. |
| `update_data_flow_definition` | mutating | Overwrite a data flow's full definition to apply a fix. |

</details>

<details>
<summary><strong>Global parameters</strong> (4 tools)</summary>

ADF allows only one Global Parameters resource per factory (name is always `"default"`) —
every parameter is a key inside its `properties` dict, not its own resource. These tools
handle that transparently: "creating"/"removing" one parameter really reads the whole set,
patches one key in/out, and writes the full set back, so siblings are never affected.

| Tool | Type | What it's for |
|---|---|---|
| `list_global_parameters` | read-only | Factory-wide sweep — name, type, value of every global parameter. |
| `get_global_parameter_definition_raw` | read-only | Full `{"type", "value"}` definition — the editable input to `update_global_parameter_definition`. |
| `create_global_parameter` | mutating | Add a brand-new global parameter; fails if the name already exists. |
| `update_global_parameter_definition` | mutating | Overwrite a global parameter's type/value (e.g. fix a stale connection string or flipped env flag). |

</details>

<details>
<summary><strong>History</strong> (4 tools)</summary>

Undo and redo for every resource type. Each takes a `resource_type` (`pipeline`, `trigger`, `linked_service`, `dataset`, `data_flow` or `global_parameter`) and its `name`.

| Tool | Type | What it's for |
|---|---|---|
| `list_snapshots` | read-only | List the named checkpoints in a resource's history. |
| `back_definition` | mutating | Undo: step one checkpoint back (like `git checkout HEAD~1`). |
| `forward_definition` | mutating | Redo: step one checkpoint forward after `back_definition`. |
| `rollback_definition` | mutating | Jump to a specific named checkpoint. |

</details>

<details>
<summary><strong>Integration runtimes</strong> (4 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_integration_runtimes` | read-only | Every integration runtime defined in the factory, with its type. |
| `get_integration_runtime_status` | read-only | State of an integration runtime (IR) — works for Azure, self-hosted, and Azure-SSIS types. For a self-hosted one also its machines: online or offline, version, last connection. |
| `start_integration_runtime` | mutating | Start a stopped **Azure-SSIS (managed)** IR. Does not work on self-hosted IRs — no remote-start API exists; that's human-only. |
| `stop_integration_runtime` | mutating | Stop a running **Azure-SSIS** IR, which costs money while it runs. Cuts off packages running on it. |

</details>

## Module layout

```text
server.py           entry point: what is specific to ADF, handed to lakeward-core
instructions.md     workflow instructions sent on connect
auth.py             your Azure login (DefaultAzureCredential)
tools/              tool implementations, one module per resource type, plus history.py
  factories.py      list_factories and per-call target resolution
  _shared.py        client construction, wire-format conversion, input validation, run queries
  _versioned.py     create, update and history, shared by every resource type
schemas/            MCP tool schemas, mirroring tools/

packages/core/lakeward_core/, shared by every platform:
server.py           options, read-only filter, dispatch, stdio transport
http_transport.py   HTTP mode: bearer token, Host and Origin checks
tool_search.py      --tool-search: find_tools, run_read_tool, run_write_tool
audit.py            audit log and redaction
checkpoints.py      snapshot files and moving between them
state.py            the platform's name, settings and state folder
```
