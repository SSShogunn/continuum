# Continuum

Persistent memory for AI agents, exposed as an MCP server. Connect Claude Code, Claude.ai, or any
MCP client and it remembers your preferences, decisions and project context across sessions
instead of starting from zero every time.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[![Continuum demo](frontend/src/assets/continuum-demo.gif)](frontend/src/assets/continuum-demo.mp4)

**Live:** [continuum.sshogunn.org](https://continuum.sshogunn.org) · Built by [Aman Singh](https://github.com/SSShogunn)

## Features

- **Persistent memory** — save and search facts, notes and standing instructions, each scoped to
  one project or global.
- **Automatic projects** — the plugin detects the git repo you're in, so the same repo is the same
  project on every machine.
- **Facts with time** — memory is stored as facts about things, each with the time it was true.
  A newer value closes the older one instead of overwriting it, so the history stays.
- **Decisions with reasons** — the assistant is told to save what you decide together with why.
- **Automatic capture** — the Claude Code plugin sends each exchange in the background, and
  decisions, solved problems and preferences are kept without anyone calling a tool.
- **Auto-injected context** — the Claude Code plugin adds relevant memory to every prompt,
  without the model having to call a tool.
- **OAuth 2.0** — PKCE with dynamic client registration; works with Claude.ai out of the box.

How the memory pipeline and plugin work: [docs/architecture.md](docs/architecture.md).

## Tech stack

| Layer | Built with |
|---|---|
| MCP server | Python, FastMCP |
| API | Python, FastAPI, Clerk auth |
| Frontend | React, Vite, TypeScript |
| Data | Postgres + pgvector |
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

The plugin brings the memory tools, relevant context on every prompt and automatic capture. To stop
capture, turn off **Automatic capture** under continuum in `/plugin` or create
`~/.continuum/capture-disabled`; prompts are then still sent to look up relevant memory, but are not
saved. Folders or git remotes listed under **Never capture from** send no prompts at all, and get no
automatic context except your global standing instructions. To stop the hooks entirely, create `~/.continuum/hook-disabled`. Tokens expire
after one year; passwords and keys matching common patterns are removed before anything is sent.
The plugin tells you at session start when a newer version is out; update steps and version pinning
are on the [releases page](https://github.com/SSShogunn/continuum/releases).

## MCP tools

| Tool | What it does |
|---|---|
| `memory_save` | Save plain sentences (facts, notes, decisions with reasons) or a standing instruction. |
| `memory_search` | Look up what is known about the things a query names: current facts and notes. |
| `memory_history` | Every fact ever recorded about one thing, including ones no longer true. |
| `memory_forget` | Mark a fact as no longer true, or delete a note or an instruction. |
| `memory_list` | The things memory knows about in a project, plus its instructions. |
| `memory_list_projects` | List your projects. |

## Run it locally

Needs Docker, a free [Clerk](https://clerk.com) app, and an LLM API key for fact extraction
(OpenAI, or any OpenAI-compatible endpoint).

```bash
# 1. Env files — each .env.example documents every variable
cp .env.example .env
cp core-mcp/.env.example core-mcp/.env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env

# 2. Secrets: POSTGRES_PASSWORD and CONTINUUM_INTERNAL_SECRET (the last must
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

## Project structure

```
core-mcp/   MCP server and memory: extraction, validation, storage, retrieval (FastMCP)
backend/    Web API: Clerk auth, OAuth, token management (FastAPI)
frontend/   Dashboard, connect flow and landing page (React + Vite)
plugin/     Claude Code plugin: hooks and memory server settings (Node)
docs/       Architecture notes
```

## License

[MIT](LICENSE) · [Privacy policy](https://continuum.sshogunn.org/privacy)
