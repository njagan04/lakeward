# Security policy

Lakeward servers act on real data platforms with the user's own credentials, so security reports are taken seriously.

## Threat model

**What a server trusts:** the identity it runs as (your Azure or other platform login) and the human approving actions in the MCP client. It can do exactly what that identity can do, on any target that identity can reach, so permissions are the boundary: grant least privilege (see each platform's README).

**What it defends against:**

| Threat | Defence |
|---|---|
| Prompt injection: text planted in run errors, outputs or definitions that tries to make the AI act | Server instructions treat all tool output as data; every write needs an explicit `reason` and shows up in the client for approval; the server is read-only by default, and write tools don't exist until it is started with `--allow-writes` |
| A bad or unwanted change | Snapshot before every change to a definition, including edits made outside the server; back, forward and rollback to any checkpoint; deletes ask for confirmation. A deleted Databricks job can only be created again as a new one, without its runs and permissions |
| Secrets leaking | The audit log records definitions only as fingerprints, write results only as plain outcome fields and errors only as type and code, and redacts what's left; in Azure Data Factory, masked secrets returned by the platform are never written back over real ones |
| Credentials passed in tool arguments | Credentials come only from the ambient login; caller arguments can't override them. A Databricks workspace is accepted only if you have a login for it, so credentials never go to an address from an argument |
| Paths and names from tool arguments | Names are checked against the platform's rules; snapshot files can't be written outside the state folder |
| Someone reaching a self-hosted server (HTTP mode) | See [HTTP mode](#http-mode) |
| A tampered snapshot | Snapshots are content-addressed and rehashed before restore; a mismatch stops the restore |
| Supply chain | Locked dependencies (`uv.lock`), Dependabot, CodeQL, OpenSSF Scorecard, actions pinned to commit SHAs, releases published to PyPI by Trusted Publishing with attestations, and [signed files](#checking-a-download) on the GitHub release |

### HTTP mode

A self-hosted server is one identity serving many callers. **Anyone with the token can do everything the server can do**, so the token is worth as much as the platform login behind it.

| Threat | Defence |
|---|---|
| A caller without the token | Every request needs it, on every path (constant-time check, 32+ characters, fails closed); refused attempts are logged with their address, never with what they sent |
| Reading the token from disk | The file is created readable only by the server's user; the server refuses to start if others can open it or someone else put it there |
| Reading the token off the network | Localhost only, unless you state that a TLS proxy is in front (`--behind-tls-proxy`) |
| A web page in the user's browser (DNS rebinding, cross-site requests) | `Host` and `Origin` allow-list, no CORS headers, and the token |
| Callers changing the same resource at once | Changes to one resource wait for each other, so each one stays in the history and can be undone |
| Exhausting the server with the token | Requests over 4 MB are refused, at most 10,000 sessions, idle ones end after 30 minutes |
| Finding out who did what | The audit log records every call, including refused writes, with the caller's address |

What is left to you:

- **Callers are told apart only by address.** Give each team its own server, token and platform identity if they need different rights.
- **Approval happens in the caller's client.** The server can't see whether a human agreed. Keep a shared server read-only unless every caller's client asks before a write.
- **The proxy is the outer wall.** It must end TLS, time out slow connections (the server itself keeps half-open ones), and be the only way in: block direct access to the server's port.
- **`FORWARDED_ALLOW_IPS`** names the proxy whose `X-Forwarded-For` is believed (default `127.0.0.1`). Set it to your proxy's address, never `*`, or callers can fake their address in the audit log.
- **To replace the token**, delete `http-token` (or change `<PLATFORM>_MCP_HTTP_TOKEN`, e.g. `ADF_MCP_HTTP_TOKEN`) and restart.

**What it does not defend against:** a compromised machine or MCP client, an identity with more permissions than it needs, and a human who approves a harmful action.

Local state (audit log and snapshots, `~/.lakeward/<platform>` by default) holds your definitions in plain text: keep it on a machine you trust. On Linux and macOS only the user running the server can open it; on Windows the default place in your user profile is private already.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting instead:
**Security** tab > **Report a vulnerability** on this repository.

Include what you found, how to reproduce it, and the impact you expect. You will get a first reply **within 7 days**, and a fix or a plan before any public disclosure.

Please don't include real credentials or a customer's data in a report. Tell us if you want to be credited in the changelog.

## Supported versions

Only the latest release (`main`) and the latest commit on `dev` receive security fixes.

## Checking a download

Releases from v0.2.0 on have the package files on their GitHub release, signed by the release workflow. To check that a file was built by this repository and not changed since, with the [GitHub CLI](https://cli.github.com/):

```bash
gh attestation verify <file> --repo njagan04/lakeward --signer-workflow njagan04/lakeward/.github/workflows/release.yml
```

The files on PyPI are the same ones, so the command works for them too.

## What is in scope

- A tool call that can act with credentials, or on a target, other than the ones the server was given
- Credentials or secrets appearing in tool results, audit logs or snapshots
- A mutating action that bypasses the required `reason`, read-only mode, or the snapshot taken before a change
- Writing files outside the server's own state folder
- Dependency vulnerabilities that are reachable through the server

## Out of scope

- What a user's own Azure, Databricks or other platform permissions allow: the servers can only do what the signed-in identity can do, so grant least privilege.
- Actions a user explicitly approved in their MCP client.
