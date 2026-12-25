# Azure Data Factory MCP server

Server `lakeward-adf` · 67 tools · [back to overview](../README.md)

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
      "args": ["--from", "lakeward", "lakeward-adf"]
    }
  }
}
```

Claude Code:

```bash
claude mcp add adf -- uvx --from lakeward lakeward-adf
```

Then ask, for example, "List my data factories" or "Why did `daily_sales_load` fail in `my-factory`?". The server starts read-only (30 tools that only read); add `--allow-writes` to the args to also expose the tools that change the factory. From a local clone, use `"command": "uv", "args": ["run", "--directory", "/path/to/lakeward", "lakeward-adf"]`.

## Configuration

Nothing is required. Authentication uses [`DefaultAzureCredential`](https://learn.microsoft.com/python/api/azure-identity/azure.identity.defaultazurecredential): Azure CLI or `azd` login, VS Code, managed identity, or a service principal via the standard `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` variables.

Every tool accepts optional `factory_name`, `resource_group` and `subscription_id`. When they are omitted, the server fills them in: the subscription from `AZURE_SUBSCRIPTION_ID` or your Azure CLI default, the resource group by looking up the factory. These optional settings are read from the environment the MCP client sets (no `.env` file is loaded):

| Variable / flag | Description |
|---|---|
| `ADF_FACTORY_NAME`, `ADF_RESOURCE_GROUP` | Default factory when a call names none |
| `AZURE_SUBSCRIPTION_ID` | Default subscription |
| `--allow-writes` or `ADF_MCP_ALLOW_WRITES=1` | Also expose the tools that change the factory. Off by default |
| `--read-only` or `ADF_MCP_READ_ONLY=1` | Force read-only even if writes are allowed elsewhere |
| `ADF_MCP_HOME` | Directory for the audit log and rollback snapshots. Default `~/.lakeward/adf` |
| `--transport http` | Serve MCP over HTTP at `/mcp` instead of stdio (self-hosting). See the root README |
| `--host`, `--port` | HTTP address, default `127.0.0.1:8765`. A non-local host needs `--behind-tls-proxy` |
| `--allowed-host HOST[:PORT]` | Extra `Host` name to accept, e.g. the public name behind a proxy (repeatable) |
| `ADF_MCP_HTTP_TOKEN` | Bearer token for HTTP mode (32+ characters). Otherwise one is created in `ADF_MCP_HOME/http-token`, readable only by you |

The old `ADF_TENANT_ID`, `ADF_CLIENT_ID`, `ADF_CLIENT_SECRET` and `ADF_SUBSCRIPTION_ID` variables are no longer read; the server refuses to start while they are set and names the `AZURE_*` variable to use instead.

## Safety

| Control | What it does |
|---|---|
| Approval | Mutating tools carry MCP annotations (`readOnlyHint`, `destructiveHint`) and require a `reason`, which clients show when asking you to approve. |
| Your identity only | Credentials come only from your Azure login, never from tool arguments. The assistant can reach exactly what your Azure RBAC allows, and names the target factory in every proposed change. |
| Snapshots | Before any change, the current definition is stored in `ADF_MCP_HOME`. `back_*`, `forward_*` and `rollback_*` move through that history. |
| Audit log | One JSON line per tool call: tool, target, reason, outcome and timing. Definitions are recorded only as a fingerprint (the content is in the snapshot), errors only as type and code, and anything left is redacted, so secrets never reach the log. |
| Read-only by default | Write tools are hidden and rejected until the server is started with `--allow-writes`. `--read-only` forces read-only in any case. |

Recommended client settings: always allow read-only tools (`list_*`, `get_*`); ask every time for mutating tools (`create_*`, `update_*`, `rerun_*`, `cancel_*`, `start_*`, `stop_*`, `rollback_*`, `back_*`, `forward_*`).

Credential expiry, permission errors and platform outages are reported, never "fixed" by the assistant.

The workflow instructions in [`instructions.md`](instructions.md) are sent to the client on connect.

## Permissions

Grant the identity the server runs as the smallest role that covers what you use, scoped to the data factory (or its resource group). Permission names are from Microsoft's [Microsoft.DataFactory operations list](https://learn.microsoft.com/en-us/azure/role-based-access-control/permissions/analytics).

| Use | Smallest role |
|---|---|
| Read-only (diagnose; the default) | The custom role below, or [Reader](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/general#reader) |
| Full use (apply fixes, rerun, roll back) | [Data Factory Contributor](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/analytics#data-factory-contributor) (`Microsoft.DataFactory/factories/*`) |

**What each group of tools needs** (all under `Microsoft.DataFactory/factories/`):

| Tools | Permissions |
|---|---|
| `list_factories` (lists only factories the login can see), `list_*`, `get_*` definitions, `get_pipeline_run_status`, `get_integration_runtime_status` | `Microsoft.DataFactory/factories/read`, `<kind>/read`, `pipelineruns/read`, `integrationruntimes/getstatus/read` |
| `get_pipeline_run_history`, `list_pipeline_runs`, `get_activity_run_history`, `get_activity_run_error` | `querypipelineruns/action` |
| `list_activity_runs`, `get_activity_run_io` | `pipelineruns/queryactivityruns/action` |
| `get_trigger_run_history` | `querytriggerruns/action` |
| `create_*`, `update_*_definition` | `<kind>/read`, `<kind>/write` |
| `rollback_*`, `back_*`, `forward_*` | `<kind>/write`, and `<kind>/delete` when the target predates the resource |
| `rerun_pipeline` · `cancel_pipeline_run` | `pipelines/createrun/action` · `pipelineruns/cancel/action` |
| `start_trigger`, `stop_trigger` | `triggers/start/action`, `triggers/stop/action` |
| `rerun_trigger_run`, `cancel_trigger_run` | `triggers/triggerruns/rerun/action`, `triggers/triggerruns/cancel/action` |
| `start_integration_runtime` | `integrationruntimes/start/action` |
| `list_*_snapshots` | none (local files only) |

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

67 tools by resource type. **Read-only** tools cannot change anything. **Mutating** tools require a `reason` and trigger an approval prompt.

<details open>
<summary><strong>Discovery</strong> (1 tool)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_factories` | read-only | Every factory your Azure login can reach, with resource group, subscription and location. Start here when no factory is named. |

</details>

<details open>
<summary><strong>Pipelines</strong> (18 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_pipelines` | read-only | List all pipeline names in the factory. |
| `get_pipeline_definition` | read-only | Activity graph (names/types/ExecutePipeline refs) only — no timeout/query/dataset detail. |
| `get_pipeline_definition_raw` | read-only | Full definition — typeProperties, queries, dataset/linked-service refs, timeout/retry policy. The evidence tool for diagnosis, and the editable input to `update_pipeline_definition`. |
| `get_pipeline_run_status` | read-only | Current status of one specific run (freshness check before rerun). |
| `get_pipeline_run_history` | read-only | Recent runs for **one** pipeline. |
| `list_pipeline_runs` | read-only | Recent runs across **the whole factory** in a time window — matches ADF Studio's Monitor tab ("last 24 hours"). |
| `get_activity_run_history` | read-only | Aggregated failure counts/last error code per activity across recent runs. |
| `get_activity_run_error` | read-only | Error detail for the failed run behind a failure event: the run that ended closest to `event_timestamp`. Usually the diagnosis starting point. |
| `list_activity_runs` | read-only | Every activity in one specific run (name/type/status/timing/activity_run_id), no input/output payload. |
| `get_activity_run_io` | read-only | Full resolved input/output payload for one specific activity run. |
| `create_pipeline` | mutating | Create a brand-new pipeline; fails if the name already exists. |
| `update_pipeline_definition` | mutating | Overwrite a pipeline's full definition to apply a fix. |
| `rerun_pipeline` | mutating | Trigger a new run. |
| `cancel_pipeline_run` | mutating | Cancel a running/hung run. |
| `list_pipeline_snapshots` | read-only | List named checkpoints in a pipeline's history. |
| `rollback_pipeline_definition` | mutating | Jump to a specific named checkpoint. |
| `back_pipeline_definition` | mutating | Step one checkpoint back (like `git checkout HEAD~1`). |
| `forward_pipeline_definition` | mutating | Step one checkpoint forward after a `back_*` call. |

</details>

<details>
<summary><strong>Triggers</strong> (13 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_triggers` | read-only | Factory-wide sweep — every trigger's name, type, runtime state. |
| `get_trigger` | read-only | One trigger's runtime state (Started/Stopped/Disabled). |
| `get_trigger_run_history` | read-only | Trigger-run history — needed for tumbling-window/event triggers, where the trigger run (not the pipeline run it invokes) is the unit that fails/reruns/cancels. |
| `create_trigger` | mutating | Create a brand-new trigger (e.g. a ScheduleTrigger); fails if the name already exists. Created Stopped. |
| `update_trigger_definition` | mutating | Overwrite a trigger's full definition to apply a fix (e.g. correct a schedule). |
| `start_trigger` | mutating | Start a stopped/disabled trigger. |
| `stop_trigger` | mutating | Stop a running trigger. |
| `rerun_trigger_run` | mutating | Rerun a specific trigger run (tumbling-window/event triggers `rerun_pipeline` can't reach). |
| `cancel_trigger_run` | mutating | Cancel a specific in-progress trigger run. |
| `list_trigger_snapshots` | read-only | List named checkpoints in a trigger's history. |
| `rollback_trigger_definition` | mutating | Jump to a specific named checkpoint. |
| `back_trigger_definition` | mutating | Step one checkpoint back. |
| `forward_trigger_definition` | mutating | Step one checkpoint forward. |

</details>

<details>
<summary><strong>Linked services</strong> (9 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_linked_services` | read-only | Factory-wide sweep of linked services. |
| `get_linked_service` | read-only | Name and type only — no connection details. |
| `get_linked_service_definition_raw` | read-only | Full definition including the real host/port/connection string. Diagnosis tool for network/config failures, and the editable input to `update_linked_service_definition`. |
| `create_linked_service` | mutating | Create a brand-new linked service; fails if the name already exists. |
| `update_linked_service_definition` | mutating | Overwrite a linked service's full definition (e.g. fix a wrong host/port). |
| `list_linked_service_snapshots` | read-only | List named checkpoints in a linked service's history. |
| `rollback_linked_service_definition` | mutating | Jump to a specific named checkpoint. |
| `back_linked_service_definition` | mutating | Step one checkpoint back. |
| `forward_linked_service_definition` | mutating | Step one checkpoint forward. |

</details>

<details>
<summary><strong>Datasets</strong> (8 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_datasets` | read-only | Factory-wide sweep — name, type, backing linked service. |
| `create_dataset` | mutating | Create a brand-new dataset; fails if the name already exists. |
| `get_dataset_definition_raw` | read-only | Full definition (schema, structure, linked-service ref, parameters) — the evidence for schema-drift diagnosis, and the editable input to `update_dataset_definition`. |
| `update_dataset_definition` | mutating | Overwrite a dataset's full definition (e.g. correct a drifted schema). |
| `list_dataset_snapshots` | read-only | List named checkpoints in a dataset's history. |
| `rollback_dataset_definition` | mutating | Jump to a specific named checkpoint. |
| `back_dataset_definition` | mutating | Step one checkpoint back. |
| `forward_dataset_definition` | mutating | Step one checkpoint forward. |

</details>

<details>
<summary><strong>Data flows</strong> (8 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `list_data_flows` | read-only | Factory-wide sweep — name and type (e.g. MappingDataFlow) for each. |
| `create_data_flow` | mutating | Create a brand-new data flow; fails if the name already exists. |
| `get_data_flow_definition` | read-only | Full Mapping Data Flow definition (sources, sinks, transformation script) — the only way to see inside the transformation graph itself. |
| `update_data_flow_definition` | mutating | Overwrite a data flow's full definition to apply a fix. |
| `list_data_flow_snapshots` | read-only | List named checkpoints in a data flow's history. |
| `rollback_data_flow_definition` | mutating | Jump to a specific named checkpoint. |
| `back_data_flow_definition` | mutating | Step one checkpoint back. |
| `forward_data_flow_definition` | mutating | Step one checkpoint forward. |

</details>

<details>
<summary><strong>Global parameters</strong> (8 tools)</summary>

ADF allows only one Global Parameters resource per factory (name is always `"default"`) —
every parameter is a key inside its `properties` dict, not its own resource. These tools
handle that transparently: "creating"/"removing" one parameter really reads the whole set,
patches one key in/out, and writes the full set back, so siblings are never affected.

| Tool | Type | What it's for |
|---|---|---|
| `list_global_parameters` | read-only | Factory-wide sweep — name, type, value of every global parameter. |
| `create_global_parameter` | mutating | Add a brand-new global parameter; fails if the name already exists. |
| `get_global_parameter_definition_raw` | read-only | Full `{"type", "value"}` definition — the editable input to `update_global_parameter_definition`. |
| `update_global_parameter_definition` | mutating | Overwrite a global parameter's type/value (e.g. fix a stale connection string or flipped env flag). |
| `list_global_parameter_snapshots` | read-only | List named checkpoints in a global parameter's history. |
| `rollback_global_parameter_definition` | mutating | Jump to a specific named checkpoint. |
| `back_global_parameter_definition` | mutating | Step one checkpoint back. |
| `forward_global_parameter_definition` | mutating | Step one checkpoint forward. |

</details>

<details>
<summary><strong>Integration runtimes</strong> (2 tools)</summary>

| Tool | Type | What it's for |
|---|---|---|
| `get_integration_runtime_status` | read-only | An IR's state — works for Azure, self-hosted, and Azure-SSIS types. Check before `start_integration_runtime`. |
| `start_integration_runtime` | mutating | Start a stopped **Azure-SSIS (managed)** IR. Does not work on self-hosted IRs — no remote-start API exists; that's human-only. |

</details>

## Module layout

```text
server.py           entry point: stdio transport, target resolution, read-only filter, dispatch
instructions.md     workflow instructions sent on connect
auth.py             your Azure login (DefaultAzureCredential)
audit.py            audit log
tools/              tool implementations, one module per resource type
  factories.py      list_factories and per-call target resolution
  _shared.py        client construction, wire-format conversion, input validation
  _checkpoints.py   snapshot, rollback, back and forward engine
schemas/            MCP tool schemas, mirroring tools/
```
