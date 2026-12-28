# Databricks MCP server

Server `lakeward-databricks` · 14 tools · [back to overview](https://github.com/njagan04/lakeward#readme)

An MCP server that reads, changes and undoes changes to the jobs of every Databricks workspace you have a login for, and finds the error behind a failed run. **It is being built and is not released yet.**

## Contents

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Safety](#safety)
- [Tool reference](#tool-reference)
- [Module layout](#module-layout)

## Quick start

Requires [uv](https://docs.astral.sh/uv/), the [Databricks CLI](https://docs.databricks.com/aws/en/dev-tools/cli/install) to log in, and access to the jobs you want to work on.

```bash
databricks auth login --host https://<your-workspace-url>
```

```json
{
  "mcpServers": {
    "databricks": {
      "command": "uvx",
      "args": ["lakeward-databricks"]
    }
  }
}
```

Claude Code:

```bash
claude mcp add databricks -- uvx lakeward-databricks
```

Then ask, for example, "List my Databricks workspaces" or "Why did the job `daily_sales_load` fail?". The server starts read-only (8 tools that only read). Add `--allow-writes` to the args to also expose the 6 tools that change the workspace. From a local clone, use `"command": "uv", "args": ["run", "--directory", "/path/to/lakeward", "--package", "lakeward-databricks", "lakeward-databricks"]`.

## Configuration

After you log in, nothing else is required. The server uses the logins you already have, through the Databricks SDK's [unified authentication](https://docs.databricks.com/aws/en/dev-tools/auth/unified-auth): the profiles in `~/.databrickscfg`, which `databricks auth login` writes, or the `DATABRICKS_*` variables.

Every tool except `list_workspaces` accepts an optional `workspace`: a profile name or a workspace host from `list_workspaces`. Only workspaces you have a login for are accepted, so your credentials are never sent to an address that came from a tool argument. Account-level profiles are left out, because they can't reach jobs.

If a call names no workspace, the server uses the first of these that is set: `DATABRICKS_HOST`, the profile in `DATABRICKS_CONFIG_PROFILE`, the CLI's `default_profile`, the profile named `DEFAULT`. If none is set and there is only one login, that one is used. Otherwise the call fails with an error that tells the assistant to ask you.

These optional settings are read from the environment the MCP client sets (no `.env` file is loaded):

| Variable / flag | Description |
|---|---|
| `DATABRICKS_HOST` | A workspace to use without a profile, with its login in the SDK's standard variables, such as `DATABRICKS_TOKEN`, or `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET`. It is listed as `(environment)` and is the default. A profile you name ignores these variables |
| `DATABRICKS_CONFIG_PROFILE` | Profile to use when a call names no workspace |
| `DATABRICKS_CONFIG_FILE` | Config file to read instead of `~/.databrickscfg` |
| `--allow-writes` or `DATABRICKS_MCP_ALLOW_WRITES=1` | Also expose the tools that change the workspace. Off by default |
| `--read-only` or `DATABRICKS_MCP_READ_ONLY=1` | Force read-only even if writes are allowed elsewhere |
| `--tool-search` or `DATABRICKS_MCP_TOOL_SEARCH=1` | List three search tools instead of all of them. Off by default, see [Tool search](#tool-search) |
| `DATABRICKS_MCP_HOME` | Directory for the audit log and saved states. Default `~/.lakeward/databricks` |
| `--transport http` | Serve MCP over HTTP at `/mcp` instead of stdio (self-hosting). See the [root README](https://github.com/njagan04/lakeward#using-it-from-your-own-code) |
| `--host`, `--port` | HTTP address, default `127.0.0.1:8765`. A non-local host needs `--behind-tls-proxy` |
| `--allowed-host HOST[:PORT]` | Extra `Host` name to accept, e.g. the public name behind a proxy (repeatable) |
| `--behind-tls-proxy` | Allow a non-local `--host`, because a proxy that handles TLS is in front |
| `DATABRICKS_MCP_HTTP_TOKEN` | Bearer token for HTTP mode (32+ characters). Otherwise one is created in `DATABRICKS_MCP_HOME/http-token`, readable only by you |

### Tool search

Some clients load every tool into the model's context. Many search tools themselves (Claude Code does by default): leave this off for them. For the others, `--tool-search` makes the server do it. The model then sees three tools: `find_tools` returns the best matches for a task, `run_read_tool` runs a tool that only reads, and `run_write_tool` runs a tool that changes the workspace. The last one is missing while the server is read-only.

Allow `run_read_tool` and ask every time for `run_write_tool`. The approval then shows the real tool as an argument, so a rule can't allow just one write tool.

## Safety

| Control | What it does |
|---|---|
| Read-only by default | Write tools are hidden and rejected until the server is started with `--allow-writes`. `--read-only` forces read-only in any case. |
| Approval | Mutating tools carry MCP annotations (`readOnlyHint`, `destructiveHint`) and require a `reason`, which clients can show when asking you to approve. |
| Your identity only | Credentials come only from your Databricks login, never from tool arguments. The assistant can reach exactly what that login can, and every answer names the workspace it came from. |
| Saved states | Before a job is changed or deleted, its current definition is saved in `DATABRICKS_MCP_HOME`, including edits made outside Lakeward. `back_definition`, `forward_definition` and `rollback_definition` move through that history. |
| Checked updates | After an update the job is read back. The answer lists fields Databricks did not store (`not_stored`), settings and tasks that are gone (`removed_settings`), a changed run identity (`runs_as_changed`) and somebody else's edit that the update replaced (`outside_edit_replaced`). |
| Deletes ask first | `delete_job`, and an undo that would delete a job, do nothing until they are called again with `confirm_delete=true`. The assistant is told to do that only after you agree. |
| Jobs deployed from source | A job managed by a bundle or by the system can't be edited, deleted or rolled back here, because the next deployment would overwrite the change. The answer names its source file if Databricks gives one. |
| Audit log | One JSON line per tool call: tool, target, reason, outcome and timing. Definitions are recorded only as a fingerprint and errors only as type and code. Anything else that looks like a secret, such as a run parameter named `password`, is redacted. |

What to know before you rely on undo:

- **A deleted job comes back as a new job.** It has a new `job_id`, and its runs and permissions are gone. Its saved states move along, and its schedule is active again if it was before. It runs as whoever restored it unless the definition has a `run_as`; the answer says so (`runs_as`, `runs_as_changed`).
- **Undo restores the job's definition**, not the data a run wrote.
- **Definitions, errors and logs are shown to the model as they are**, and saved states hold definitions in plain text. Keep secrets in a Databricks secret scope, not in a job's settings.

Recommended client settings: always allow the read-only tools (`list_*`, `get_*`, `whoami`) and ask every time for the others.

Expired logins, missing permissions and platform outages are reported, never "fixed" by the assistant.

The workflow instructions in [`instructions.md`](https://github.com/njagan04/lakeward/blob/main/packages/databricks/lakeward_databricks/instructions.md) are sent to the client on connect. For the threat model, see [SECURITY.md](https://github.com/njagan04/lakeward/blob/main/SECURITY.md).

## Tool reference

14 tools. **Read-only** tools cannot change anything. **Mutating** tools require a `reason`, and clients that follow the MCP annotations ask you before running them. Job and run ids are text, because some clients can't hold numbers that long exactly.

### Workspaces (2 tools)

| Tool | Type | What it's for |
|---|---|---|
| `list_workspaces` | read-only | Every workspace you have a login for, with its host and which one is the default. Start here when no workspace is named. |
| `whoami` | read-only | The user or service principal the calls run as. |

### Jobs (5 tools)

| Tool | Type | What it's for |
|---|---|---|
| `list_jobs` | read-only | The workspace's jobs with id, name, creator, cron schedule and whether it is paused. Can look up one exact name. |
| `get_job_definition` | read-only | A job's full definition, who it runs as and whether it is managed by a bundle. The editable input to `update_job_definition`. |
| `create_job` | mutating | Create a job; fails if one with its name exists. A schedule in it is active at once unless it is paused. |
| `update_job_definition` | mutating | Replace a job's whole definition to apply a fix. The current one is saved first. |
| `delete_job` | mutating | Delete a job, after a confirmation. |

### Runs (3 tools)

| Tool | Type | What it's for |
|---|---|---|
| `list_job_runs` | read-only | Recent runs of one job or the whole workspace, newest first, optionally with one result ("failed in the last 24 hours"). |
| `get_run` | read-only | One run's result, parameters and times, and the last attempt of each task. |
| `get_run_error` | read-only | Error, trace and logs of every task that failed by itself, followed into loops and jobs started by jobs. Takes a `run_id`, or a `job_id` for its last failed run. Usually the diagnosis starting point. |

`list_jobs` and `list_job_runs` return 100 rows unless you set `limit` (up to 1,000), and say when there are more. Traces and logs are cut to their last 4,000 characters. At most 10 failed tasks are shown per run.

### History (4 tools)

Undo and redo for jobs. Each takes `resource_type` (always `job` for now) and the job's `id`.

| Tool | Type | What it's for |
|---|---|---|
| `list_snapshots` | read-only | The saved states of a job, oldest first, with their name, time and reason. |
| `back_definition` | mutating | Undo: step one saved state back. |
| `forward_definition` | mutating | Redo: step one saved state forward after `back_definition`. |
| `rollback_definition` | mutating | Jump to a saved state by name. |

## Module layout

```text
server.py           entry point: what is specific to Databricks, handed to lakeward-core
instructions.md     workflow instructions sent on connect
schemas.py          MCP tool schemas
tools/
  workspaces.py     your Databricks logins, and the connection to the workspace of a call
  jobs.py           reading and changing jobs
  runs.py           runs, and finding the real error behind a failed run
  history.py        undo, redo, rollback and saved states
```

What every platform shares (options, read-only filter, HTTP mode, tool search, audit log, saved states) is in [`lakeward-core`](https://github.com/njagan04/lakeward/tree/main/packages/core).
