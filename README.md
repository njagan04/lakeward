# Data Platform MCP

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![MCP](https://img.shields.io/badge/MCP-compatible-6E56CF)](https://modelcontextprotocol.io/)

**Model Context Protocol servers that let AI assistants diagnose, repair and roll back data platform workloads, with a human approving every change.**

Data Platform MCP gives any MCP-compatible AI client (Claude, GitHub Copilot in VS Code, Cursor, Windsurf, Cline and others) safe operational access to your data platforms. Point it at a failing Azure Data Factory pipeline and it finds the root cause from run history, activity errors and raw definitions, proposes a fix, applies it only after you approve, verifies the result, and rolls back if the fix did not work.

## Contents

- [Supported platforms](#supported-platforms)
- [Highlights](#highlights)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Safety model](#safety-model)
- [Example prompts](#example-prompts)
- [Tool reference](#tool-reference)
- [Project layout](#project-layout)
- [Development](#development)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Security](#security)

## Supported platforms

| Platform | Server | Status |
|---|---|---|
| Azure Data Factory | `mcp_adf` | Available, 66 tools |
| Microsoft Fabric | `fabric-mcp` | Planned |
| Databricks | `databricks-mcp` | Planned |

Each platform ships as its own server, so you enable only the ones you use.

## Highlights

- **Evidence before action.** The assistant reads run history, activity errors and the real pipeline, dataset, linked service and data flow definitions before it proposes anything.
- **Human in the loop.** Every mutating tool takes a stated `reason` and triggers an approval prompt in the client.
- **Reversible by design.** Pipelines, triggers, datasets, linked services, data flows and global parameters are snapshotted before every change. Step back, step forward or restore any named checkpoint.
- **Audited.** Every tool call is written to a JSON Lines audit log, without credentials.
- **Lightweight.** Pure Python, no database or service to run.

## How it works

```text
 Diagnose  ->  Propose  ->  Approve  ->  Apply  ->  Verify
                                                      |
                                       not fixed?  -> Undo (back to the snapshot)
```

1. **Diagnose.** Find the failing activity, read its input and output, and read the real configuration behind it.
2. **Propose.** State the root cause, the fix, the tools that will apply it and how it will be verified.
3. **Approve and apply.** One change at a time, each shown to you with its reason before it runs.
4. **Verify.** Re-run and check the real outcome, not just the definition that was written.
5. **Undo if needed.** Return to the previous checkpoint; history is never deleted.

## Quick start

**Prerequisites:** Python 3.11+ and a service principal with access to the target Azure Data Factory (Reader to diagnose; Data Factory Contributor to apply changes).

```bash
git clone https://github.com/njagan04/mcp-servers.git
cd mcp-servers
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # macOS/Linux: .venv/bin/pip
```

Create a `.env` file in the repository root (see [Configuration](#configuration)), then register the server in your MCP client's configuration:

```json
{
  "mcpServers": {
    "adf": {
      "command": "C:\\path\\to\\mcp-servers\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\mcp-servers\\mcp_adf\\server.py"],
      "env": { "PYTHONPATH": "C:\\path\\to\\mcp-servers" }
    }
  }
}
```

Use absolute paths. `PYTHONPATH` lets `server.py` import the `mcp_adf` package when the client launches it from another working directory.

### Where the config goes

The server speaks standard MCP over stdio, so it works with any MCP client. The block above uses the common `mcpServers` format; place it in your client's config:

| Client | Config location |
|---|---|
| Claude Desktop | `claude_desktop_config.json` (Settings > Developer > Edit Config) |
| Cursor | `~/.cursor/mcp.json` or `.cursor/mcp.json` in a project |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Cline / Roo Code | MCP Servers panel > Configure |
| VS Code (GitHub Copilot) | `.vscode/mcp.json`, using a top-level `"servers"` key instead of `"mcpServers"` |
| Claude Code | `claude mcp add` or `.mcp.json` in a project |

Restart or reload the client after editing its config.

> A packaged install (`uvx`, one command per platform) is in progress.

## Configuration

Set these in `.env` at the repository root:

| Variable | Description |
|---|---|
| `ADF_TENANT_ID` | Microsoft Entra tenant ID |
| `ADF_CLIENT_ID` | Service principal client ID |
| `ADF_CLIENT_SECRET` | Service principal client secret |
| `ADF_SUBSCRIPTION_ID` | Azure subscription ID |
| `ADF_RESOURCE_GROUP` | Resource group that contains the factory |
| `ADF_FACTORY_NAME` | Data Factory name |

Never commit `.env`; it is gitignored.

## Safety model

| Control | What it does |
|---|---|
| Approval prompts | Every mutating tool carries MCP annotations (`readOnlyHint`, `destructiveHint`) and requires a `reason`, which clients show when asking you to approve. |
| Fixed target | The factory, subscription and credentials come only from server configuration; a tool call cannot redirect them. |
| Snapshots | Before any change, the current definition is stored in the gitignored `project/` folder. `back_*`, `forward_*` and `rollback_*` tools move through that history like git. |
| Audit log | One JSON line per tool call (arguments, outcome, duration), never including credentials. |

**Recommended tool permissions** in your client (for example Claude Desktop: Settings > Connectors; VS Code and Cursor: per-tool approval settings):

| Tools | Setting |
|---|---|
| Read-only (`list_*`, `get_*`) | Always allow |
| Mutating (`create_*`, `update_*`, `rerun_*`, `cancel_*`, `start_*`, `stop_*`, `rollback_*`, `back_*`, `forward_*`) | Ask every time |

Credential expiry, permission errors and platform outages are reported to you and never "fixed" by the assistant.

**Client instructions.** Paste the workflow instructions below into your client's custom or project instructions so the assistant follows the diagnose, propose, apply, verify workflow.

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

## Example prompts

- "Why did the `daily_sales_load` pipeline fail last night?"
- "Show every failed run in the last 24 hours, grouped by error."
- "The copy activity keeps timing out. Find the cause and propose a fix."
- "Undo the change we just made to the `customers` dataset."

## Tool reference

66 tools, grouped by resource type. **Read-only** tools cannot change anything. **Mutating** tools require a `reason` argument and trigger an approval prompt in the client.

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

## Project layout

```text
mcp_adf/                  Azure Data Factory server
├── server.py             entry point: stdio transport and tool dispatch
├── auth.py               service principal authentication
├── audit.py              audit log writer
├── tools/                tool implementations, one module per resource type
│   ├── _shared.py        client construction, wire-format conversion, input validation
│   └── _checkpoints.py   snapshot, rollback, back and forward engine
└── schemas/              MCP tool schemas, mirroring tools/
project/                  runtime state, gitignored: _snapshot/ and _logs/
```

## Roadmap

- [x] Azure Data Factory: diagnosis, remediation and rollback across 7 resource types
- [ ] Packaging with uv (`uvx` install), read-only mode, CI
- [ ] Microsoft Fabric server
- [ ] Databricks server
- [ ] Optional guardrail using a local embedding model
- [ ] PyPI release

## Contributing

Issues and pull requests are welcome. For a new platform or a large change, please open an issue first to discuss the design.


## Security

Please do not report security issues in public issues. Use GitHub's private vulnerability reporting (Security tab > Report a vulnerability).
