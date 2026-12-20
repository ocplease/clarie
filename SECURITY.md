# Security Policy

## Reporting a vulnerability

Please **don't** open a public issue for security problems.

Report it privately through GitHub instead: go to the repository's **Security** tab and click **Report a vulnerability**.
Include what you found, how to reproduce it, and what an attacker could do with it.

We'll acknowledge the report within a few days, keep you updated while we fix it, and credit you in the release notes
unless you'd rather stay anonymous.

## Scope

In scope:

- The desktop app in this repository: the macOS shell (`app/`, `src/`), the Windows shell (`windows/`), the local backend
  (`backend/`) and the dashboard (`web/`).
- The local HTTP API the backend serves on `127.0.0.1`, the MCP server (`backend/mcp_server.py`) and the in-app updater
  (`backend/updater.py`).

The Clarie cloud services (accounts, billing, the model proxy, cloud subtitles) aren't in this repository, but please report
problems with them the same way.

## Notes for reviewers

- `config/cloud.json` contains a Supabase **publishable** key. It is meant to ship inside the client, and access is enforced by
  row-level security on the server. It isn't a secret.
- Model-provider keys never reach the client: Clarie cloud keeps them server-side. In bring-your-own-key mode (`MP_LLM_*`,
  `ANTHROPIC_API_KEY`) the keys come from your environment or the OS keychain and are never written to the repository.
