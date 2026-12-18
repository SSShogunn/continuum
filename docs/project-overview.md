# Continuum: project overview

A plain explanation of what the project is, what it is built with, and what the terms mean. Use it to prepare for an interview.

## 1. The pitch

**Continuum is persistent memory for AI assistants.** An AI like Claude forgets everything when a session ends. Continuum gives it a memory that lasts: your preferences, your decisions and why you made them, and facts about your projects and machines. Any tool that speaks the MCP protocol can connect to it, including Claude Code and Claude.ai.

Say it in one breath: *"It's an MCP server that stores what an AI should remember, with a web dashboard to manage it and a Claude Code plugin that feeds the right memory into every prompt."*

## 2. What a user sees

1. Sign up on the dashboard and create a token (or connect Claude.ai through OAuth).
2. Install the Claude Code plugin and paste the token.
3. Work normally. At session start the assistant receives your standing rules. On each prompt it receives the few facts and notes that relate to what you typed. When a session ends, the plugin saves what is worth keeping.
4. Open the dashboard to browse, search, edit, export or delete memory, see the entity graph and check usage.

## 3. The big picture

```mermaid
flowchart LR
    CC["Claude Code<br/>+ Continuum plugin (Node hooks)"]
    CA["Claude.ai / any MCP client"]
    DASH["Dashboard<br/>React + Vite"]
    BE["Backend API<br/>FastAPI + Clerk"]
    CORE["Core MCP server<br/>FastMCP, Python"]
    DB[("Postgres + pgvector")]
    LLM["LLM API<br/>fact extraction"]

    CC -->|"MCP + hook calls, JWT"| CORE
    CA -->|"MCP, OAuth 2.0"| CORE
    DASH --> BE
    BE -->|"internal calls, shared secret"| CORE
    CORE --> DB
    BE --> DB
    CORE --> LLM
```

| Part | Folder | What it does | Built with |
|---|---|---|---|
| Core MCP server | `core-mcp/` | The memory engine. Exposes MCP tools and a hook endpoint, extracts facts with an LLM, stores and retrieves memory | Python 3.13, FastMCP, asyncpg, pgvector, fastembed, `openai` SDK + `instructor`, Pydantic, Alembic |
| Backend API | `backend/` | Login, OAuth server, token minting and revocation, dashboard API that calls the core | Python, FastAPI, SQLAlchemy (async), Clerk, PyJWT, Alembic |
| Frontend | `frontend/` | Landing page, sign-in, dashboard (memory, graph, connections, usage, export, settings) | React, TypeScript, Vite, Tailwind CSS v4, shadcn/Radix UI, d3-force (graph), Recharts, Clerk |
| Plugin | `plugin/` | Claude Code hooks that inject memory and capture sessions | Node.js, no dependencies |
| Infra | compose files, `.github/` | Run everything, expose it, test and release | Docker Compose, Cloudflare Tunnel, GitHub Actions |

Tooling: `uv` for Python, `pnpm` for the frontend, `oxlint` for linting, `pytest` and `node --test` for tests.

## 4. How the memory works

Memory is not a pile of text. It has four kinds of thing:

| Kind | Meaning | Example |
|---|---|---|
| **Entity** | A thing you can say several facts about | a server, a service, a project, a person |
| **Fact** | One short claim about an entity, with the time it was true | "the API listens on port 8080", valid from March |
| **Note** | A decision with its reasons, or a how-to, that does not fit one line | "Why we picked SQLite over Postgres" |
| **Instruction** | A standing rule for the assistant | "never add code comments" |

Key behaviours:

- **Saving**: text goes to a background job. An LLM proposes entities, facts, notes and instructions. Plain code checks every proposal before it is written. Anything the model made up is rejected.
- **Time**: a newer value closes the older one instead of overwriting it, so you can see what changed and when.
- **Retrieval**: starts from the things your prompt names, then returns their current facts and notes. Results are always about something you mentioned.
- **Scoping**: every item belongs to one account and is either global or tied to one project. The plugin detects the project from the git repository.
- **Privacy**: secrets such as keys, tokens and passwords are removed before anything is stored or sent to the model.

## 5. Security and login

```mermaid
sequenceDiagram
    participant U as User
    participant D as Dashboard
    participant B as Backend
    participant C as Core MCP
    U->>D: sign in (Clerk)
    D->>B: create a token
    B-->>U: JWT signed with the private key (RS256)
    U->>C: MCP request with the JWT
    C->>C: verify with the public key, check the revocation list
    C-->>U: that user's memory only
```

- **Clerk** handles sign-up and sign-in for the dashboard.
- The backend signs **JWTs with RS256**: it holds the private key, the core holds only the public key, so the core can verify tokens but never create them.
- **OAuth 2.0 with PKCE and dynamic client registration** lets Claude.ai connect without a manual token. Access tokens last one hour and refresh tokens rotate. Plugin tokens made on the dashboard last one year.
- **Revocation**: the core polls the backend every 30 seconds for revoked token ids, authenticated with a shared internal secret.
- Every query is filtered by the account id, so one user can never read another's memory.

## 6. The Claude Code plugin

Plain Node scripts registered as hooks in `plugin/hooks/hooks.json`:

| Hook | When it runs | What it does |
|---|---|---|
| `SessionStart` | A session opens | Fetches standing instructions and the project's key facts |
| `UserPromptSubmit` | Before each prompt is sent | Fetches memory relevant to the prompt and adds it to the context. Skips what was already shown in this session |
| `PreCompact` / `SessionEnd` | Context is compacted or the session ends | Sends the transcript to be turned into memory in the background |

It has no dependencies on purpose, so installing it is just a copy. It also tells you at session start when a newer version exists.

## 7. Glossary

| Term | Meaning |
|---|---|
| **MCP (Model Context Protocol)** | An open protocol that lets an AI client call tools on a server. Continuum is an MCP server |
| **FastMCP** | The Python library used to build the MCP server |
| **Embedding** | A list of numbers that represents the meaning of text, so similar meanings are close together. Made locally with `fastembed` (model `bge-small-en-v1.5`, 384 numbers) |
| **pgvector** | A Postgres extension that stores embeddings and finds the nearest ones |
| **Semantic search** | Searching by meaning using embeddings, not by exact words |
| **Structured output** | Making the LLM return JSON that matches a schema. Done with `instructor` and Pydantic |
| **Hook** | A script a tool runs automatically at a set moment, here inside Claude Code |
| **JWT / RS256** | A signed token. RS256 means signed with a private key and checked with a public key |
| **OAuth 2.0 + PKCE** | The standard login flow for apps. PKCE protects it for apps that cannot keep a secret |
| **Dynamic client registration** | An app registers itself with the OAuth server automatically |
| **Clerk** | A hosted service for user sign-up and sign-in |
| **Cloudflare Tunnel** | Exposes a local service to the internet without opening a port |
| **Alembic** | Database migrations: versioned changes to the table layout |
| **Async / asyncpg** | Code that waits for the database without blocking other work |

## 8. Testing and delivery

- Core: `pytest` unit tests against a real Postgres, with the LLM replaced by a fake. A separate **eval suite** runs the real model on 74 sample texts and scores the facts it extracts (recall, precision, wrong notes, secret leaks), split into a tuning set and a held-out set.
- Plugin: Node's built-in test runner, run on Ubuntu and Windows.
- CI (GitHub Actions): validates the plugin, requires a version bump when the plugin changes, runs core tests with migrations, lints and builds the frontend, and publishes a release when the plugin version changes.

## 9. Interesting problems you solved

- **Duplicates and stale facts**: changed from storing text blobs to storing facts with validity times, so a new value closes the old one.
- **Model making things up**: every extracted fact must quote the source and its value must appear in the text. Code, not the model, decides what is saved.
- **Noise in injected context**: retrieval starts from named entities and returns only a few current facts, and never repeats what was already shown in the session.
- **Secrets**: removed by pattern before storage and before any model call.
- **Cost control**: extraction results are cached and a daily token limit pauses jobs instead of failing them.
- **Prompt tuning**: changes were kept only when the eval scores improved, which avoided the cycle of fixing one case and breaking another.

## 10. Questions you may get

**What problem does it solve?** AI assistants forget between sessions. This gives them durable, searchable memory that follows you across tools.

**Why MCP?** It is the standard way to give AI clients tools, so one server works with Claude Code, Claude.ai and others.

**Why Postgres with pgvector instead of a separate vector database?** One database for relational data, full-text search and vector search. Fewer moving parts to run and explain.

**Why generate embeddings locally?** No per-call cost, no data sent out for that step, and fast enough on CPU with a small model.

**How do you stop the LLM from corrupting memory?** It only proposes. Validation code checks quotes, value types and names, and the database enforces uniqueness.

**Why a separate backend and core?** The backend deals with people and login (Clerk, OAuth, tokens). The core deals with memory and only trusts signed tokens. Neither needs the other's secrets, except one shared internal secret for revocation.

**What are the limits?** The small, cheap model adds some noise, and a decision that names no specific thing can fail to be saved as a note. Both are known and listed in the docs.

**What would you do next?** Notes that do not need an entity, a stricter rule against invented attributes, and building a test set from real prompts.

## 11. Run it

```bash
cp .env.example .env && cp core-mcp/.env.example core-mcp/.env
cp backend/.env.example backend/.env && cp frontend/.env.example frontend/.env
docker compose up -d --build
```

Needs a free Clerk app and an LLM API key. The README has the full steps, including generating the JWT keys.
