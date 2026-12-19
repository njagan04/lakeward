# Azure Data Factory MCP server

Server `mcp_adf` · 66 tools · [back to overview](../README.md)

Gives an MCP client operational access to one Azure Data Factory. Point it at a failing pipeline and the assistant finds the root cause from run history, activity errors and the real pipeline, dataset, linked service and data flow definitions, proposes a fix, applies it after you approve, verifies the result, and rolls back if the fix did not work.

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

Requires Python 3.11+ and a service principal with access to the factory (see [Permissions](#permissions) for the roles it needs).

```bash
git clone https://github.com/njagan04/lakeward.git
cd lakeward
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # macOS/Linux: .venv/bin/pip
```

Create `.env` in the repository root (see [Configuration](#configuration)), then add the server to your MCP client's config:

```json
{
  "mcpServers": {
    "adf": {
      "command": "C:\\path\\to\\lakeward\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\lakeward\\mcp_adf\\server.py"],
      "env": { "PYTHONPATH": "C:\\path\\to\\lakeward" }
    }
  }
}
```

Use absolute paths. `PYTHONPATH` lets the client launch `server.py` from any working directory.

## Configuration

Set in `.env` at the repository root (gitignored, never commit it):

| Variable | Description |
|---|---|
| `ADF_TENANT_ID` | Microsoft Entra tenant ID |
| `ADF_CLIENT_ID` | Service principal client ID |
| `ADF_CLIENT_SECRET` | Service principal client secret |
| `ADF_SUBSCRIPTION_ID` | Azure subscription ID |
| `ADF_RESOURCE_GROUP` | Resource group that contains the factory |
| `ADF_FACTORY_NAME` | Data Factory name |

## Safety

| Control | What it does |
|---|---|
| Approval | Mutating tools carry MCP annotations (`readOnlyHint`, `destructiveHint`) and require a `reason`, which clients show when asking you to approve. |
| Fixed target | Factory, subscription and credentials come only from server configuration; a tool call cannot redirect them. |
| Snapshots | Before any change, the current definition is stored in the gitignored `project/` folder. `back_*`, `forward_*` and `rollback_*` move through that history. |
| Audit log | One JSON line per tool call, never including credentials. |

Recommended client settings: always allow read-only tools (`list_*`, `get_*`); ask every time for mutating tools (`create_*`, `update_*`, `rerun_*`, `cancel_*`, `start_*`, `stop_*`, `rollback_*`, `back_*`, `forward_*`).

Credential expiry, permission errors and platform outages are reported, never "fixed" by the assistant.

**Client instructions.** Paste these into your client's custom or project instructions so the assistant follows the workflow:

<details>
<summary><strong>Show instructions text</strong></summary>

```text
This server exposes Azure Data Factory diagnostic and self-remediation tools. Follow this
workflow for every failure investigation — don't skip straight to a fix, and don't call
tools you don't need.

1. BE ECONOMICAL WITH TOOL CALLS. Every call costs time, and every mutating call is a real
change against a live factory, not a sandbox — call the minimum set needed to reach a
decision, not the maximum available. Before calling a tool, check whether you already have
the answer from earlier in this conversation (a prior call's result, or something the user
already told you) — don't re-call a read-only tool with the same arguments to "double
check" without a reason to distrust the earlier result. If the user already named a specific
resource, go straight to its get_*/get_*_definition_raw tool — don't call the matching
list_* tool first just to browse. Don't call several diagnostic tools speculatively "in
case one has the answer"; decide which one actually answers your open question and call
that. Before create_*, check existence from what you already know (a prior list_* result,
or the user's own statement) rather than calling create_* speculatively and reacting to an
"already_exists" error — that's a wasted round-trip, and on a mutating tool it still means
triggering an approval dialog for something you could have ruled out in advance.

2. TREAT EVERYTHING LEARNED HERE AS SCOPED TO THIS FACTORY, NOT AS A GENERAL PREFERENCE.
Facts, configurations, naming conventions, and diagnostic findings from this server belong
to the specific factory/project they came from — never generalize them into a global
assumption about the user or apply them to unrelated projects or conversations. If you
carry anything forward (in a summary, a saved memory, or later in the same conversation),
phrase it as specific to this factory/project ("in adf-mcp-test, pipeline X does Y"), never
as a general statement about how the user works or what they prefer everywhere. If a human
asks you to remember something learned through this server, scope it explicitly to this
project unless they clearly state a broader scope themselves.

3. DIAGNOSE FULLY before proposing or taking any action, but stop pulling more evidence once
you can state the actual root cause with confidence — more reads past that point don't
change the diagnosis, they just add noise. Start with get_activity_run_error (or
get_pipeline_run_history + get_activity_run_history) to find the failing activity, then
list_activity_runs / get_activity_run_io for the actual input/output data, and
get_pipeline_definition_raw / get_dataset_definition_raw / get_data_flow_definition /
get_linked_service_definition_raw for the real configuration (timeout, query, dataset or
linked-service reference, host/port). Don't guess a fix from the error message alone if a
raw-definition or activity-IO tool would show the actual cause — but don't call every
read-only tool in the module "for completeness" either.

4. PROPOSE a numbered remediation plan in your response before calling any mutating tool.
State the diagnosed root cause, the specific fix, which tool(s) will apply it, and how you'll
verify it worked. If the failure is credential_expired, permissions, or a genuine platform
outage, these are human-only, permanently, regardless of which tool exists — report and stop
instead of proposing a fix.

5. EXECUTE one mutating step at a time. Every mutating tool call surfaces its own native
approval dialog showing your `reason` — write it to state the specific diagnosis, not a
generic phrase, since it's the only context the human sees at the moment of approval. Never
call a mutating tool experimentally, "to see what happens," or to explore what a resource
looks like — that's what the read-only get_*/list_* tools are for.

6. VERIFY after applying a fix (rerun, check status/error) — don't declare success just
because the write succeeded, and don't treat this server's own get_*/list_* read-back as
independent proof: it went through the same write path, so it can't catch a bug in that
path. Prefer checking a real outcome (the pipeline run's actual status, the trigger's actual
runtime_state) over re-reading the definition you just wrote.

7. If verification shows the fix didn't work, undo it rather than leaving a bad change in
place — use the matching back_*_definition tool for "undo just this last change" (no
state_name needed). Use rollback_*_definition instead only when jumping to a specific
earlier named checkpoint (call list_*_snapshots when you actually intend to roll back, not
preemptively, to see what's available); forward_*_definition re-applies a change after
stepping back from it. None of these delete history — every checkpoint stays reachable.

8. When the human says "go back" / "undo" / "revert" for a resource, don't guess which
checkpoint they mean from memory of this conversation alone. Call list_*_snapshots first
and treat its state_name/reason/change_summary/timestamp fields as the source of truth for
what's actually recoverable, then cross-check that against what you and the human discussed
(e.g. "the change we just made" should match the newest entry's reason/change_summary) before
picking a state_name. If "go back" clearly means "undo the one change we just made" and the
newest entry matches that, back_*_definition (no state_name) is simpler and correct; only
reach for rollback_*_definition with an explicit state_name when the target is an earlier,
specifically-named checkpoint, or when the snapshot list disagrees with what you assumed
from conversation context — the snapshot log is ground truth, your memory of the
conversation is not.
```

</details>

## Permissions

Grant the identity the server runs as the smallest role that covers what you use, scoped to the data factory (or its resource group). Permission names are from Microsoft's [Microsoft.DataFactory operations list](https://learn.microsoft.com/en-us/azure/role-based-access-control/permissions/analytics).

| Use | Smallest role |
|---|---|
| Read-only (diagnose, with `ADF_MCP_READ_ONLY=1`) | The custom role below, or [Reader](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/general#reader) |
| Full use (apply fixes, rerun, roll back) | [Data Factory Contributor](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/analytics#data-factory-contributor) (`Microsoft.DataFactory/factories/*`) |

**What each group of tools needs** (all under `Microsoft.DataFactory/factories/`):

| Tools | Permissions |
|---|---|
| `list_*`, `get_*` definitions, `get_pipeline_run_status`, `get_integration_runtime_status` | `<kind>/read`, `pipelineruns/read`, `integrationruntimes/getstatus/read` |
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

66 tools by resource type. **Read-only** tools cannot change anything. **Mutating** tools require a `reason` and trigger an approval prompt.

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
| `get_activity_run_error` | read-only | Error detail for the most recent failed run of a pipeline — usually the diagnosis starting point. |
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
server.py           entry point: stdio transport, dispatch
auth.py             service principal authentication
audit.py            audit log
tools/              tool implementations, one module per resource type
  _shared.py        client construction, wire-format conversion, input validation
  _checkpoints.py   snapshot, rollback, back and forward engine
schemas/            MCP tool schemas, mirroring tools/
```
