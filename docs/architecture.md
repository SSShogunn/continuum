# Architecture

Internals of the memory pipeline and the Claude Code plugin. See the [README](../README.md) for
setup and usage.

## Memory pipeline

Saving a memory does more than store a blob:

1. `memory_save` stores the raw entry (name/type/recall/description/content) with its own
   embedding, immediately searchable via `memory_search`. Re-saving identical content is a no-op:
   no re-embedding, no graph job.
2. A `build_graph_job` is queued to the `worker` (arq on Redis). An LLM call (provider-agnostic via
   `litellm`, schema-validated with `instructor` + Pydantic, retried with `tenacity`) extracts
   **entities** (name, type from a fixed taxonomy, one-line summary) and **relationships**
   between them. Each relationship carries a one-sentence `fact`, its own embedding, and
   optional `valid_at` / `invalid_at` times.
3. **Entity resolution** (`memory/resolve.py`): each extracted entity is matched against existing
   nodes by embedding (cosine gate, then an LLM judgement on the candidates), so "Postgres" and
   "PostgreSQL" become one node rather than two.
4. **Edge resolution** (`memory/edges.py`): the memory's own previous edges are replaced. Each new
   edge is compared with existing live edges between the same entities (or semantically close
   ones). An LLM marks it as a duplicate (skipped) or as contradicting older edges, which get
   `invalid_at` / `expired_at` set instead of being deleted — a lightweight temporal history.
5. Facts are returned by `memory_search` alongside matching memories (hybrid semantic +
   full-text, only live edges). They are more precise than whole-blob search, since a query only
   has to match one claim.
6. Deleting a memory cascades to the edges it produced (FK on `entity_edge.episode_name`).

Embeddings are computed locally in `core-mcp` with `fastembed` (`BAAI/bge-small-en-v1.5`, 384
dimensions, override with `CONTINUUM_EMBEDDING_MODEL`). Vector search runs natively in Postgres via
`pgvector`'s `<=>` operator and HNSW indexes; lexical search uses Postgres full-text indexes, and
the two are fused with reciprocal rank fusion.

## Auth & revocation

MCP tokens are RS256 JWTs minted by `backend` and verified by `core-mcp`. There are two kinds:

- **OAuth sessions** (Claude.ai, `claude mcp add`): a one-hour access token plus a rotating
  refresh token.
- **Dashboard tokens** (the Claude Code plugin): created on the Connections page, valid for one
  year.

`core-mcp` polls `backend` for revocations every `CONTINUUM_REVOCATION_POLL_SECONDS` (default
30s), via `CONTINUUM_INTERNAL_SECRET` / `CONTINUUM_BACKEND_PUBLIC_URL`. Revoking a connection or
token from the dashboard's Connections page takes effect within that window.

## Auto-injected context

Retrieval above is model-invoked — the client has to decide to call `memory_search`. `POST
/hook/context` is a second path: client-side automation (e.g. a Claude Code `UserPromptSubmit`
hook) can get relevant memory injected into *every* message without that decision. It embeds the
query once, gates on a top-1 cosine check so irrelevant messages inject nothing, and returns a
blob meant to be dropped straight into the host's context.

**Recall tiers** control what gets injected, independent of a memory's subject `type`:

| tier | behavior |
| --- | --- |
| `always` | Bypasses relevance gating — injected on every message, full text, under a char budget. |
| `relevance` (default) | Gated and ranked by similarity; renders as compact fact lines, not full content. |
| `manual` | Never auto-injected — explicit `memory_search`/`memory_list` only. |

Retrieval details:

- **Scope.** Every memory is global (`project = ''`) or belongs to one project. A hook call
  searches global plus the project resolved from its folder. Other projects contribute only
  semantic hits above `CONTINUUM_HOOK_CROSS_PROJECT_FLOOR` (default 0.82, at most
  `CONTINUUM_HOOK_CROSS_PROJECT_LIMIT`), labelled "(from project …)". Standing rules come only from
  global and the current project.
- **Embedded once.** The query is embedded a single time and reused for the gate and for every
  memory and fact search.
- **Gate.** The current scope is searched only if its best memory or fact clears
  `CONTINUUM_HOOK_RELEVANCE_GATE` (default 0.72). bge-small scores even unrelated text around
  0.65–0.70, so vague prompts ("write a commit message") inject nothing.
- **Relative floor.** Past the gate, each semantic hit must sit within `CONTINUUM_HOOK_ITEM_MARGIN`
  (default 0.05) of the best match of its kind (memories and facts separately) and above
  `CONTINUUM_HOOK_ITEM_FLOOR` (default 0.55). Only the tight cluster around
  the best match rides along. Lexical hits are exact-term matches and are kept.
- **Ranked together.** Global, project and cross-project results are deduped and ranked together
  (memories: `top_k`, facts: `CONTINUUM_HOOK_FACT_LIMIT`), not concatenated.
- **Short prompts** (under `CONTINUUM_HOOK_QUERY_EXPAND_CHARS`, usually deictic — "do the same for
  the other one") get the last 6 transcript turns folded into the query.
- **Link fan-out:** matches fan out one hop along hand-curated `[[wikilinks]]`
  (`CONTINUUM_HOOK_LINK_FANOUT`), a stronger relatedness signal than raising `top_k`.

**Per-session dedup.** Hooks send Claude Code's `session_id`. The server keeps, in Redis per
account and session (`CONTINUUM_HOOK_SESSION_TTL_SECONDS`, default 24h), the digest of the standing
rules last sent and the memories/facts already surfaced:

- `SessionStart` (startup, resume, clear, compact) calls `/hook/context` with
  `event: "session_start"`: it returns the project note and standing rules, and resets the
  session's record — compaction or `/clear` removed earlier injections from the model's view.
- Each prompt then gets standing rules only if they changed mid-session (marked "updated"), and
  only memories/facts this session hasn't been shown.
- Hooks that send no `session_id` (older installs) keep the inject-everything behaviour. A Redis
  failure degrades to sending, never to dropping.

### The plugin

`.claude-plugin/marketplace.json` makes this repository a plugin marketplace with one plugin,
`plugin/`:

| file | role |
| --- | --- |
| `.claude-plugin/plugin.json` | version, and the token the user is asked for at install |
| `.mcp.json` | the memory server, authenticated with that token |
| `hooks/hooks.json` | which events run which script |
| `scripts/context_inject.js` | `SessionStart` + `UserPromptSubmit`: calls `/hook/context`, reports newer releases |
| `scripts/session_capture.js` | `PreCompact` + `SessionEnd`: calls `/hook/session` |
| `scripts/lib.js` | secret removal, project detection, server calls |

Claude Code stores the token as a sensitive plugin option and passes it to the hooks as
`CLAUDE_PLUGIN_OPTION_API_TOKEN`. Plain Node with no dependencies (Node 18+). Every failure path
(no token, dead network, timeout) exits 0, so a hook can never block a prompt; a rejected token is
reported once at session start.

Claude Code installs and updates the plugin. Users receive a change only when `version` in
`plugin.json` goes up, which continuous integration enforces. Pushing a new version to `main`
publishes a GitHub release `v<version>` after the checks pass.

When a session starts or resumes, the hook asks GitHub for the latest release, at most once a day,
and shows the update commands if it is newer than the installed version. It never updates by
itself, and stays silent if the check fails. Create `~/.continuum/update-check-disabled` to stop
the check.

Prompts and transcripts have common password and key patterns replaced with `[redacted]` before
they are sent. This is pattern matching, so it cannot recognise every secret.

Touching `~/.continuum/hook-disabled` turns both hooks off.

Projects are resolved on the server from what the hook sends. The hook walks up from Claude
Code's `cwd` to the enclosing git repo (a `.git` directory, or a `.git` file for worktrees and
submodules, following `commondir` to the main repo's config) and sends `repo_root` plus the
`origin` remote URL (else the first remote). The server normalises the remote
(`git@github.com:me/app.git` and `https://github.com/me/app` are the same) and looks it up in the
`project` table, then falls back to the repo path; an unknown repo becomes a new project named
after it, with a numeric suffix if another repo already has that name. Remotes and paths are
recorded as seen, so a repo cloned on Linux and on Windows resolves to the same project. Outside
any repo nothing is sent and only global memory is used. `CONTINUUM_PROJECT=<slug>` in the
environment overrides detection (`-` forces global).

## Session capture

Memory used to only get *written* when a model chose to call `memory_save` mid-conversation — the
same "only if it remembers" problem as retrieval. The capture hook posts transcript text to
`POST /hook/session`, which enqueues a background job that extracts durable facts (decisions,
preferences, standing rules, project state) and saves them directly.

- **Incremental.** It runs at `PreCompact` and `SessionEnd`, sending only the turns added since the
  session's last successful capture (offset in the plugin's data folder, `capture-state/`). Long sessions are
  captured piece by piece instead of only their last 40k chars. Injected text (`isMeta`,
  `<command-…>`/`<system-reminder>` wrappers) is skipped so the extractor isn't fed its own memories.
- **Background upload at session end.** Claude Code gives `SessionEnd` hooks from a plugin only
  1.5 seconds by default, so the hook hands the upload to a detached process and exits at once.
  `PreCompact` uploads before the hook exits.
- **Scoped per fact.** The extractor marks each candidate `global` (true in every project) or
  `project` (about this repo) and gives it a category. With no project detected, project facts
  are dropped rather than filed as global. Capture never creates an always-on rule: a new rule is
  saved at the relevance tier for you to promote, and an existing entry keeps its tier.
- **Merges instead of overwriting.** The extractor sees the existing entries most related to the
  transcript *with their content* (global and the current project), and is asked for complete
  updated content when it reuses a name. A rewrite is accepted only if the model saw the entry and
  the result is at least `CONTINUUM_CAPTURE_MIN_REWRITE_RATIO` of the old size; otherwise only
  new lines are appended. Names are unique per account; an existing entry is updated where it
  lives, and a name already taken by another project gets a project suffix instead.
- **Near-duplicates.** A new entry within `CONTINUUM_CAPTURE_DEDUP_SIMILARITY` cosine of an existing
  one is merged into it (new lines appended) instead of competing with it on every search.
- **Unchanged saves are free.** `memory_save` with identical content skips re-embedding and the
  LLM graph extraction.

Disable capture with `~/.continuum/capture-disabled` — context injection keeps running.

## Tests

```bash
cd core-mcp && PYTHONPATH=. uv run pytest tests   # hook context assembly, capture merge rules, storage
node --test plugin/test/plugin.test.js    # plugin hooks against a fake server
```
