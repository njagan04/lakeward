# Changelog

Notable changes to Lakeward, newest first. Versions follow [semantic versioning](https://semver.org/); the format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

## [0.3.0] - 2026-12-29

### Added
- **Databricks jobs:** a new server, `lakeward-databricks` (`uvx lakeward-databricks`, 24 tools), finds the task that really failed in a run, edits jobs, repairs, starts and cancels runs, and undoes changes. It uses the logins in `~/.databrickscfg` or the `DATABRICKS_*` variables and is read-only by default. Tested on Azure Databricks ([README](https://github.com/njagan04/lakeward/blob/main/packages/databricks/README.md)).
- **Databricks clusters:** the same server reads, starts, restarts, stops and changes all-purpose clusters, with undo. A change that would restart a running cluster asks first.

### Changed
- **Breaking:** the Azure Data Factory server is now the package `lakeward-adf`: start it with `uvx lakeward-adf`. The `lakeward` package gets no more versions, and the `lakeward adf` command is gone. Each platform is its own package, so you install only the ones you use. The Python module is now `lakeward_adf` instead of `mcp_adf`, which matters only if you start it with `python -m`.
- What every platform's server needs (audit log, undo history, tool search, HTTP mode) is in a shared package, `lakeward-core`, installed along with the server. Existing history keeps working.
- The first read of a definition asks Azure once instead of three times: a factory search is remembered for the calls that follow, together with its Git connection.

### Fixed
- **Security:** on Linux and macOS the undo history and the audit log can be opened only by the user running the server. Other users of the same machine could read them before; existing folders are restricted at the next start.
- A brief network failure no longer fails `list_factories` or the first call to a factory: listing the subscriptions is tried again, like every other Azure call.
- A connection that hangs is given up after 10 seconds and tried again, instead of after 300.
- Rolling back to an edit made outside the server could restore a newer one of the same name. Each is now saved under its own name (`outside-edit`, `outside-edit-2`).

## [0.2.0] - 2026-12-26

v0.1.1 was tagged but never published, so this release has its changes too.

### Changed
- **Breaking:** the history tools are one each instead of one per resource type: `back_definition`, `forward_definition`, `rollback_definition` and `list_snapshots` take a `resource_type` and a `name`. These 4 replace 24 tools such as `back_pipeline_definition`, so clients load less. Update any approval rules that name the old tools. Existing history keeps working.
- `rollback_definition` moves to the named checkpoint the way `back_definition` and `forward_definition` do, and returns `moved_to`, instead of adding a copy of it to the history.
- The tools that list runs return the newest 100 by default and say when there are more (`limit`, up to 1,000). A busy factory's day could fill a model's whole context.
- One shared engine runs the history tools (create, update, snapshots, rollback, back, forward) of every resource kind (about 1,300 fewer lines).

### Added
- **Git-connected factories are pointed out.** A change made here goes to the live factory only, and the next publish from ADF Studio can overwrite it. The assistant now sees which repository and branch a factory is connected to whenever it reads or changes a definition, and is told to say so before you approve.
- `rerun_pipeline` can repeat a failed run (`run_id`) with that run's own parameters, and continue from the failed activity (`from_failed_activity`). Before, every rerun started over with default parameters unless the assistant passed them. `get_pipeline_run_status` shows a run's parameters, and `list_activity_runs` marks the steps a resumed run did not repeat.
- The tools that list pipeline, activity and trigger runs take a `status`, filtered by Azure.
- `list_integration_runtimes` and `stop_integration_runtime` (Azure-SSIS). `get_integration_runtime_status` shows a self-hosted runtime's machines, with their state, version and last connection.
- **HTTP mode** for self-hosting a server for a chatbot or agent: `--transport http` serves MCP at `/mcp` on localhost, every request needs a bearer token, another address needs a TLS proxy in front (`--host`, `--allowed-host`, `--behind-tls-proxy`), and `Host`/`Origin` are checked against DNS rebinding. The audit log records each caller's address.
- **Tool search** (`--tool-search`, off by default) for clients that load every tool into the model's context: they see `find_tools`, `run_read_tool` and `run_write_tool` instead, and the server finds the right tool by keywords. Nothing extra to install.
- A `lakeward <platform>` command (`lakeward adf`), the form MCP registries use. `lakeward-adf` stays.
- Listing in the official MCP Registry as `io.github.njagan04/lakeward-adf`, published by the release workflow.
- One-click install in VS Code.
- Each GitHub release has the package files and their signature, so you can check that a download was built by this repository ([how](https://github.com/njagan04/lakeward/blob/main/SECURITY.md#checking-a-download)).

### Security
- Security reports get a first reply within 7 days ([policy](https://github.com/njagan04/lakeward/blob/main/SECURITY.md#reporting-a-vulnerability)).
- Changes to the same resource now wait for each other. Made at the same time (several HTTP callers, or parallel tool calls), they could leave the history pointing at the wrong version, so an undo restored the wrong one.
- The audit log records write attempts on a read-only server.
- Needs `mcp` 1.30 or later.

### Fixed
- `back_definition` restores the state the last change replaced. After an undo followed by a new change, it restored the version that had been undone.
- The `update_*` tools accept an ADF Studio export, like the `create_*` tools do.
- `get_activity_run_error` finds a step that failed long before the run ended.
- Global parameter writes no longer overwrite a change someone else made after they were read (#14).
- `get_activity_run_error` diagnoses the failed run at the requested event time, not the latest failure in the window, so a later failure or an automatic retry is no longer reported instead (#15; thanks @Sonike, #18).
- `get_activity_run_io` no longer comes back marked as failed: the server took the activity's own `error` for the tool's.
- `get_trigger` returns the trigger's full `definition`. It returned only the name, type and state, although `update_trigger_definition` asks for its output, so an assistant had to guess the schedule and pipelines it was replacing.
- Starting or stopping a trigger no longer makes its next change record a false outside-edit (#16).
- `get_pipeline_definition` now shows which pipeline an `ExecutePipeline` activity runs.
- `start_integration_runtime` returns at once instead of waiting until the runtime is up, which can take longer than a client waits for an answer.
- A factory is no longer reported as "not found" when Azure refused the search: the message says so and names the role that is probably missing. `list_factories` explains an empty list when the login sees no subscriptions.
- A refused `create_*` (a bad definition or a masked secret) no longer leaves a `before-creation` checkpoint behind.
- `update_*` on a resource that doesn't exist returns `<kind>_not_found` instead of an Azure error.
- The Azure SDK's escape-sequence warnings no longer fill the client's server log on first start.

## [0.1.0] - 2026-12-24

First public release: the Azure Data Factory MCP server, 67 tools.

- Diagnose failed pipeline, activity and trigger runs, following nested pipeline chains; read and edit pipelines, datasets, data flows, linked services, triggers and global parameters; rerun and cancel runs.
- Read-only by default; write tools only with `--allow-writes`.
- Every change needs a reason, is snapshotted first (including edits made outside the server) and can be undone with `back_*`, `forward_*` and `rollback_*`.
- Any factory your Azure login can reach, chosen per call, with `list_factories`.
- Audit log of every call that records actions, not data.
- Published to PyPI by Trusted Publishing with attestations.

[0.3.0]: https://github.com/njagan04/lakeward/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/njagan04/lakeward/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/njagan04/lakeward/releases/tag/v0.1.0
