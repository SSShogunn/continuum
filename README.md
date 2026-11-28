# Continuum

Persistent memory for AI agents, exposed as an MCP server. Connect Claude Code, Claude.ai, or any
MCP client and it remembers your preferences, decisions and project context across sessions
instead of starting from zero every time.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[![Continuum demo](frontend/src/assets/continuum-demo.gif)](frontend/src/assets/continuum-demo.mp4)

**Live:** [continuum.sshogunn.org](https://continuum.sshogunn.org) · Built by [Aman Singh](https://github.com/SSShogunn)

## Features

- **Persistent memory** — save, search, list and delete entries, each scoped to one project or
  global, with a category (rule, preference, decision, fact, …).
- **Automatic projects** — hooks detect the git repo you're in, so the same repo is the same
  project on every machine.
- **Knowledge graph** — saved memories are extracted into entities and one-sentence facts.
  Facts a newer memory contradicts are marked no-longer-true instead of deleted.
- **Auto-injected context** — an optional Claude Code hook adds relevant memory to every prompt,
  without the model having to call a tool.
- **Session capture** — the same hook saves durable facts from your sessions and merges them
  into existing entries instead of duplicating.
- **OAuth 2.0** — PKCE with dynamic client registration; works with Claude.ai out of the box.

How the memory pipeline and hooks work: [docs/architecture.md](docs/architecture.md).

## Tech stack

| Layer | Built with |
|---|---|
| MCP server | Python, FastMCP, arq worker |
| API | Python, FastAPI, Clerk auth |
| Frontend | React, Vite, TypeScript |
| Data | Postgres + pgvector, Redis |
| Hooks | Node (no dependencies) |
| Infra | Docker Compose |

## Try it

1. Sign up at [continuum.sshogunn.org](https://continuum.sshogunn.org).
2. Connect a client:
   - **Claude Code:** `claude mcp add --transport http continuum https://continuum-mcp.sshogunn.org/mcp`
   - **Claude.ai:** Settings → Connectors → Add custom connector → `https://continuum-mcp.sshogunn.org/mcp`
3. Optional — install the Claude Code hooks for auto-injected context and session capture
   (needs Node 18+):
   ```bash
   curl -fsSL https://continuum-mcp.sshogunn.org/install_hook.js | node
   ```
   On Windows PowerShell: `irm https://continuum-mcp.sshogunn.org/install_hook.js | node -`

## MCP tools

| Tool | What it does |
|---|---|
| `memory_save` | Save, overwrite or append to an entry (`project` and `category` set where it lives). |
| `memory_search` | Semantic search over a project plus global memories, with matching knowledge-graph facts. |
| `memory_list` / `memory_delete` | List entries, delete one. |
| `memory_list_projects` | List your projects. |

## Run it locally

Needs Docker, a free [Clerk](https://clerk.com) app, and an LLM API key for fact extraction
(any [litellm provider](https://docs.litellm.ai/docs/providers)).

```bash
# 1. Env files — each .env.example documents every variable
cp .env.example .env
cp core-mcp/.env.example core-mcp/.env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env

# 2. Secrets: POSTGRES_PASSWORD, REDIS_PASSWORD and CONTINUUM_INTERNAL_SECRET (the last must
#    match in backend/.env and core-mcp/.env)
openssl rand -hex 32

# 3. RS256 keypair: backend signs MCP tokens, core-mcp verifies them. Paste each as one line
#    with literal \n into CONTINUUM_BACKEND_JWT_PRIVATE_KEY (backend) and
#    CONTINUUM_JWT_PUBLIC_KEY (core-mcp).
openssl genrsa -out jwt.pem 2048 && openssl rsa -in jwt.pem -pubout -out jwt.pub.pem
awk 'NF {printf "%s\\n", $0}' jwt.pem && awk 'NF {printf "%s\\n", $0}' jwt.pub.pem
rm jwt.pem jwt.pub.pem

# 4. Start everything
docker compose up -d --build
```

Add your Clerk keys to `backend/.env` and `frontend/.env`, and the LLM key to `core-mcp/.env`.
Then open <http://localhost:3000>, sign up, and connect a client to
`http://localhost:8788/mcp`. Migrations run on boot.

Tests:

```bash
cd core-mcp && PYTHONPATH=. uv run pytest tests
node --test hooks/test/hooks.test.js
```

## Project structure

```
core-mcp/   MCP server, memory pipeline, knowledge graph, arq worker (FastMCP)
backend/    Web API: Clerk auth, OAuth, token management (FastAPI)
frontend/   Dashboard, connect flow and landing page (React + Vite)
hooks/      Claude Code hooks, installer and updater (Node) + tests
docs/       Architecture notes
```

## License

[MIT](LICENSE) · [Privacy policy](https://continuum.sshogunn.org/privacy)
