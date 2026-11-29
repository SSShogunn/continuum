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
- **Automatic projects** — the plugin detects the git repo you're in, so the same repo is the same
  project on every machine.
- **Knowledge graph** — saved memories are extracted into entities and one-sentence facts.
  Facts a newer memory contradicts are marked no-longer-true instead of deleted.
- **Auto-injected context** — the Claude Code plugin adds relevant memory to every prompt,
  without the model having to call a tool.
- **Session capture** — the plugin also saves durable facts from your sessions and merges them
  into existing entries instead of duplicating.
- **OAuth 2.0** — PKCE with dynamic client registration; works with Claude.ai out of the box.

How the memory pipeline and plugin work: [docs/architecture.md](docs/architecture.md).

## Tech stack

| Layer | Built with |
|---|---|
| MCP server | Python, FastMCP, arq worker |
| API | Python, FastAPI, Clerk auth |
| Frontend | React, Vite, TypeScript |
| Data | Postgres + pgvector, Redis |
| Claude Code plugin | Node hooks (no dependencies) |
| Infra | Docker Compose |

## Try it

1. Sign up at [continuum.sshogunn.org](https://continuum.sshogunn.org).
2. Connect a client:
   - **Claude Code:** create a token on the dashboard's Connections page, then install the plugin
     and paste the token when asked (needs Node 18+):
     ```
     /plugin marketplace add SSShogunn/continuum
     /plugin install continuum@continuum
     ```
   - **Claude.ai:** Settings → Connectors → Add custom connector → `https://continuum-mcp.sshogunn.org/mcp`

The plugin brings the memory tools, context on every prompt and session capture. Tokens expire
after one year; passwords and keys matching common patterns are removed before anything is sent.

Used the old `curl | node` installer? Remove it first so memory isn't added twice:

```bash
curl -fsSL https://github.com/SSShogunn/continuum/releases/download/hooks-latest/uninstall_hook.js | node
claude mcp remove continuum
```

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
`http://localhost:8788/mcp`. Migrations run on boot. To point the plugin at your local server,
start Claude Code with `CONTINUUM_MCP_URL=http://localhost:8788`.

Tests:

```bash
cd core-mcp && PYTHONPATH=. uv run pytest tests
node --test plugin/test/plugin.test.js
```

## Project structure

```
core-mcp/   MCP server, memory pipeline, knowledge graph, arq worker (FastMCP)
backend/    Web API: Clerk auth, OAuth, token management (FastAPI)
frontend/   Dashboard, connect flow and landing page (React + Vite)
plugin/     Claude Code plugin: hooks and memory server settings (Node) + tests
docs/       Architecture notes
```

## License

[MIT](LICENSE) · [Privacy policy](https://continuum.sshogunn.org/privacy)
