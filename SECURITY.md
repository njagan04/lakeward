# Security policy

Lakeward servers act on real data platforms with the user's own credentials, so security reports are taken seriously.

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
