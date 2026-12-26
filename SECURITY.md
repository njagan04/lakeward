# Security policy

Lakeward servers act on real data platforms with the user's own credentials, so security reports are taken seriously.

## Threat model

**What a server trusts:** the identity it runs as (your Azure or other platform login) and the human approving actions in the MCP client. It can do exactly what that identity can do, on any target that identity can reach, so permissions are the boundary: grant least privilege (see each platform's README).

**What it defends against:**

| Threat | Defence |
| --- | --- |
| Prompt injection: text planted in run errors, outputs or definitions that tries to make the AI act | Server instructions treat all tool output as data; every write needs an explicit `reason` and shows up in the client for approval; the server is read-only by default, and write tools don't exist until it is started with `--allow-writes` |
| A bad or unwanted change | Snapshot before every change, including edits made outside the server; back, forward and rollback to any checkpoint; deletes ask for confirmation |
| Secrets leaking | The audit log records definitions only as fingerprints, write results only as plain outcome fields and errors only as type and code, and redacts what's left; masked secrets returned by the platform are never written back over real ones |
| Credentials passed in tool arguments | Credentials come only from the ambient login; caller arguments can't override them |
| Paths and names from tool arguments | Names are checked against the platform's rules; snapshot files can't be written outside the state folder |
| Someone reaching a self-hosted server (HTTP mode) | Every request needs the deployment's bearer token (constant-time check, 32+ characters, fails closed); localhost only unless a TLS proxy is in front; `Host`/`Origin` allow-list against DNS rebinding; the audit log records each caller's address |
| A tampered snapshot | Snapshots are content-addressed and rehashed before restore; a mismatch stops the restore |
| Supply chain | Locked dependencies (`uv.lock`), Dependabot, CodeQL, OpenSSF Scorecard, actions pinned to commit SHAs, releases published to PyPI by Trusted Publishing with attestations |

**What it does not defend against:** a compromised machine or MCP client, an identity with more permissions than it needs, and a human who approves a harmful action.

Local state (audit log and snapshots, `~/.lakeward/<platform>` by default) holds your definitions in plain text: keep it on a machine you trust.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting instead:
**Security** tab > **Report a vulnerability** on this repository.

Include what you found, how to reproduce it, and the impact you expect. You will get an acknowledgement within a few days, and a fix or a plan before any public disclosure.

## Supported versions

Only the latest commit on the default branch (`dev`) and the latest release receive security fixes.

## What is in scope

- A tool call that can act with credentials, or on a target, other than the ones the server was given
- Credentials or secrets appearing in tool results, audit logs or snapshots
- A mutating action that bypasses the required `reason`, read-only mode, or the snapshot taken before a change
- Writing files outside the server's own state folder
- Dependency vulnerabilities that are reachable through the server

## Out of scope

- What a user's own Azure, Databricks or other platform permissions allow: the servers can only do what the signed-in identity can do, so grant least privilege.
- Actions a user explicitly approved in their MCP client.
