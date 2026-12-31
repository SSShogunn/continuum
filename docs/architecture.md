# Architecture

Internals of the memory pipeline and the Claude Code plugin. See the [README](../README.md) for
setup and usage.

## Memory

Memory is **facts about things, each with the time it was true**, plus notes and standing
instructions. An LLM only proposes; plain code checks and writes.

| Kind | Meaning |
| --- | --- |
| Entity | A thing that can have several facts: a machine, service, project, person. Never an IP, port, date or sentence. |
| Fact | One value of one attribute of one entity, one sentence, the quote it came from, `valid_from` / `valid_to`. |
| Note | A decision with its reasons, or a how-to, attached to an entity. |
| Instruction | A standing rule for the assistant. |

**Saving.** `memory_save`, a dashboard import or the replay command queue a job in a Postgres table
(`FOR UPDATE SKIP LOCKED`; the server runs the loop, so there is no separate worker). A job:

1. removes secrets by pattern;
2. asks the model for entities, facts, notes and instructions (`openai` SDK with `instructor`,
   cached by prompt, bounded by a daily token budget);
3. checks every proposal in code: the quote and the value must appear in the source text, names must
   look like names, values must match the attribute type, machine facts cannot belong to software;
4. asks the model, in a second call, which current facts the text says are no longer true;
5. writes in one transaction: a newer value closes the older one (single-valued attributes) or sits
   beside it (multi-valued), repeated values only refresh `last_confirmed_at`, and ended facts get
   a `valid_to`.

If nothing at all was kept and the text is 80 characters or more, it is stored as a note on the
first entity found, or on the project's own entity when there is none.

**Reading.** Retrieval starts from the entities a query names (exact name or alias, then fuzzy
name, then the nearest entity cards by embedding) and returns their current facts and notes.
The server's built-in instructions tell connected assistants to search before answering and to save
a decision together with its reason.

Embeddings are computed locally with `fastembed` (`BAAI/bge-small-en-v1.5`, 384 dimensions) and
searched with `pgvector`.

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

Retrieval through `memory_search` needs the model to decide to call it. `POST /hook/context` is the
second path: the plugin calls it at session start and before every prompt, so relevant memory is
added without that decision.

- **Session start** returns the standing instructions and the project entity's current facts.
- **Each prompt** returns current facts and notes about the entities the prompt (or the last few
  turns) names, at most 8 stated facts and 3 notes. The hook never injects inferred facts.
- **No repeats.** The plugin sends the ids already shown in the session as `exclude`, and a digest of
  the instructions, which are repeated only when they change.
- **Scope.** Global entities plus the current project; other projects stay hidden.
- Every call is logged like a tool call, so injections appear in the Activity view.

### Automatic capture

`UserPromptSubmit` writes the prompt to a queue in the plugin data folder. `Stop` runs with
`async`, so it never delays the session, adds `last_assistant_message` to that entry and posts
every finished entry. An entry is removed only after the server accepts it, so a failed post is
retried at the next turn. The transcript file is not read. Subagent turns are not captured.

`/hook/capture` appends the turns of one session to a single queued job, which runs after ten idle
minutes or once it reaches the chunk size. Extraction uses its own prompt that keeps decisions,
solved problems and preferences. Compared with a deliberate save, a capture never becomes a
fallback note, only the user's words can set an instruction or end a fact, and it stops for the day
after half of the daily token limit. `CONTINUUM_CAPTURE_EXTRACTION_MODEL` picks its model: over
three runs of the seven capture eval cases, `gpt-5.4-mini` passed 18 of 21. With an earlier prompt it passed
19 and `gpt-5.4-nano` 12. There are no held-back capture cases yet.

### The plugin

`.claude-plugin/marketplace.json` makes this repository a plugin marketplace with one plugin,
`plugin/`:

| file | role |
| --- | --- |
| `.claude-plugin/plugin.json` | version, and the token the user is asked for at install |
| `.mcp.json` | the memory server, authenticated with that token |
| `hooks/hooks.json` | which events run which script |
| `scripts/context_inject.js` | `SessionStart` + `UserPromptSubmit`: calls `/hook/context`, reports newer releases |
| `scripts/capture.js` | `UserPromptSubmit` + `Stop`: sends each exchange to `/hook/capture` |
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

Prompts have common password and key patterns replaced with `[redacted]` before
they are sent. This is pattern matching, so it cannot recognise every secret.

Touching `~/.continuum/hook-disabled` turns the hooks off.

With automatic capture off, the prompt is still sent for lookup, and is left out of the activity log.
In a folder under **Never capture from**, no prompt is sent, and session start sends no project
details. With the dashboard's Auto-context switch off, the server returns no context and discards
captured turns.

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
