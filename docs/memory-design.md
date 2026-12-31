# Continuum memory: design

Written as the plan for the rebuild and kept as the design record. Section 15 says what was built and what was left out.

## 1. One-paragraph summary

Continuum v2 stores memory as **facts about entities, with time**. An LLM does exactly one job:
it turns text into proposed facts. Plain database rules decide what is a duplicate, what is
current and what is history. Retrieval starts from the entities a prompt names and returns
their current facts, so a result is always *about* something the user mentioned. Instructions
(standing rules) and notes (how-tos, decisions) are stored separately from facts, because they
are not facts.

## 2. Why: problems verified in the live data (2026-12-15)

| Problem | Evidence | Root cause in v1 |
|---|---|---|
| Flat search scores | Every `memory_search` hit scored 0.014–0.016 | Raw RRF (`1/(60+rank)`) × recency decay; no floor on the tool path |
| Noise in auto-injected context | Design prompts got facts from unrelated work projects | Similarity search over 8k loose facts and 520 blobs; keyword hits bypass the floor |
| Stale facts | atlas shown at `192.0.2.10` and `192.0.2.20` | Old IP lives in the text of an older profile note; contradiction checks are limited to one project and to edges near the same nodes |
| Temporal layer barely works | 24 of 8,496 edges ever invalidated | LLM contradiction judge rarely fires; re-saving a memory deletes and recreates its edges with `valid_at = now` |
| Duplicate nodes | 3 nodes for one service, 60 duplicates total | No unique constraint; concurrent jobs race |
| Junk graph | 3,412 of 6,779 nodes have one link (`Built 2026-12-08`, whole sentences) | Values and phrases extracted as nodes |
| Leaks | 18 facts from a `manual` memory reachable by the hook; 117 edges from archived memories still in the graph view | Visibility rules repeated per query and forgotten in some |
| Long results | Entries up to 8,603 chars, returned in full | Blob is the unit of storage and of retrieval |

## 3. Concepts

| Concept | What it is | Example |
|---|---|---|
| **Entity** | A thing that can have more than one fact about it | `atlas` (machine), `Caddy` (service), `continuum` (project) |
| **Attribute** | A named property, with cardinality and value type | `tailscale_ip`: one value, type ip · `runs`: many values, type entity |
| **Fact** | `(entity, attribute, value)` + one sentence + validity interval | `atlas.tailscale_ip = 192.0.2.20`, valid from 2026-10-31 |
| **Relation** | A fact whose value is another entity (this is the graph) | `Caddy RUNS_ON atlas` |
| **Note** | Knowledge that is not a single fact: a how-to, a decision with its reasons | `atlas › Echo Dot stereo streaming` |
| **Instruction** | A standing rule or preference for the assistant | "never add code comments" |
| **Source** | The raw text facts and notes came from | a `memory_save` call, an import, a replayed v1 memory |

The rule that keeps the graph clean: **a node must be something that can have more than one fact
about it.** IPs, ports, dates, versions and paths are values, never entities.

### 3.1 The idea in plain words

Think of a card index:

| Concept | Everyday picture |
|---|---|
| Entity | An index card for one thing (`atlas`) |
| Attribute | A labelled field on the card (`tailscale_ip`). The field knows if it holds one value or many, and what type. |
| Fact | A dated line written in one field (`tailscale_ip = 192.0.2.20`, from Oct 31) |
| Relation | A line whose value is another card (`runs: Caddy`). Draw those lines and you get the graph. |
| Note | A page stapled to the card: a how-to or a decision that does not fit on one line |
| Instruction | A sticky note on your monitor: a rule for how the assistant should behave |
| Source | The receipt you keep: the raw text a line or page came from |

![Continuum concepts drawn as a card index: an index card for atlas, a stapled note, a sticky-note instruction and a source receipt](img/concepts-card-index.svg)

### 3.2 How the pieces connect

```mermaid
flowchart LR
    SRC["Source<br/>the raw text that came in"]
    ENT(["Entity<br/>a thing"])
    ATTR["Attribute<br/>name, one or many values, value type"]
    FACT["Fact<br/>entity + attribute + value<br/>valid from, valid to"]
    NOTE["Note<br/>how-to or decision"]
    INST["Instruction<br/>standing rule"]

    SRC -->|"LLM proposes"| FACT
    SRC -->|"LLM proposes"| NOTE
    SRC -->|"LLM proposes"| INST
    ENT -->|"has"| FACT
    ENT -->|"has"| NOTE
    ATTR -->|"describes"| FACT
    FACT -->|"value is another entity: a relation"| ENT
```

An instruction belongs to no entity. It is not about a thing, it is about how to behave.

### 3.3 One real example: atlas

Entities are the nodes you see in the graph. Values live on the entity as attributes, so they do
not become nodes of their own.

```mermaid
flowchart LR
    Caddy(["Caddy · service"]) -->|RUNS_ON| atlas(["atlas · machine"])
    PG(["Postgres · service"]) -->|RUNS_ON| atlas
    Immich(["Immich · service"]) -->|RUNS_ON| atlas
    atlas -->|CONNECTED_VIA| TS(["Tailscale · network"])
    atlas -.- card["<b>atlas, attributes</b><br/>os = Ubuntu 24.04<br/>shell = fish<br/>tailscale_ip = 192.0.2.20 · current<br/>tailscale_ip = 192.0.2.10 · closed 2026-10-31"]
```

Solid arrows are relations between entities. The dotted box is the card you see when you click the
node, with its current values and its history.

### 3.4 What changes in the graph

Today the graph around atlas contains values and phrases as nodes. In v2 those become attributes.

```mermaid
flowchart LR
    subgraph before ["v1: nodes around atlas"]
        f1(["atlas"])
        f1 --- j1["Built 2026-12-08"]
        f1 --- j2["fish shell"]
        f1 --- j3["192.0.2.10"]
        f1 --- j4["Caddy blocks a subdomain to a local port"]
        f1 --- j5["planned daily system-summary email script"]
        f1 --- s1(["Caddy"])
    end
    subgraph after ["v2: nodes around atlas"]
        f2(["atlas"])
        f2 --- s2(["Caddy"])
        f2 --- s3(["Postgres"])
        f2 --- s4(["Tailscale"])
    end
```

### 3.5 Which concept does a piece of knowledge become?

```mermaid
flowchart TD
    Q{"A new piece of knowledge"}
    Q --> R{"A rule for how the assistant should behave?"}
    R -->|yes| I["Instruction"]
    R -->|no| C{"One short claim, true or false, about a named thing?"}
    C -->|yes| F["Fact"]
    C -->|no| N["Note: a how-to, a decision with its reasons, a procedure"]
```

| Text | Becomes |
|---|---|
| "Never add comments to code" | Instruction |
| "atlas's Tailscale IP is 192.0.2.20" | Fact on `atlas` |
| "Caddy runs on atlas" | Fact whose value is an entity: a relation |
| "How to pair two Echo Dots over Bluetooth with PipeWire" | Note on `atlas` |
| "Why we picked X over Y, and what we gave up" | Note on the project entity |
| "Built 2026-12-08" | Not an entity. A value, for example `atlas.last_rebuilt`. |

### 3.6 Life of a fact

Facts are never edited or deleted by a write. A newer value closes the older one, so history stays.

```mermaid
stateDiagram-v2
    [*] --> Current: value stated for the first time
    Current --> Current: same value seen again, last_confirmed_at updated
    Current --> Closed: newer value for the same slot, valid_to set
    Closed --> [*]: kept as history
```

For an attribute with one value (`tailscale_ip`) there is one slot, so a new value always closes the
old one. For an attribute with many values (`runs`) each value has its own slot, so `Caddy` and
`Postgres` both stay current.

## 4. Schema

All tables are owned by `core-mcp` and created by one new Alembic revision. v1 tables stay
untouched until cutover (phase 8).

```mermaid
erDiagram
    ENTITY ||--o{ ENTITY_ALIAS : "known as"
    ENTITY ||--o{ FACT : "has"
    ENTITY ||--o{ FACT : "is the value of"
    ENTITY ||--o{ NOTE : "has"
    ATTRIBUTE ||--o{ ATTRIBUTE_ALIAS : "known as"
    ATTRIBUTE ||--o{ FACT : "names"
    SOURCE ||--o{ FACT : "produced"
    SOURCE ||--o{ NOTE : "produced"
    INSTRUCTION {
        text slug
        text text
    }
    EXTRACTION_CACHE {
        text key
        jsonb response
    }
    JOB {
        text kind
        text status
    }
```

`instruction`, `extraction_cache` and `job` stand alone: an instruction is not about an entity,
the cache is keyed by a hash, and a job only points at its payload.

```sql
entity (
  id            bigserial primary key,
  owner         text not null,
  name          text not null,
  name_norm     text not null,
  kind          text not null check (kind in
                ('person','organization','project','machine','service','technology','network','place')),
  project       text not null default '',
  summary       text not null default '',
  card_embedding vector(384),
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (owner, name_norm)
)

entity_alias (
  owner      text not null,
  alias_norm text not null,
  entity_id  bigint not null references entity(id) on delete cascade,
  primary key (owner, alias_norm)
)

attribute (
  owner       text not null,
  name        text not null,
  cardinality text not null check (cardinality in ('one','many')),
  value_type  text not null check (value_type in
              ('entity','text','ip','port','url','path','date','number','bool','version')),
  created_at  timestamptz not null default now(),
  primary key (owner, name)
)

attribute_alias (
  owner     text not null,
  alias     text not null,
  attribute text not null,
  primary key (owner, alias),
  foreign key (owner, attribute) references attribute(owner, name) on update cascade
)

source (
  id         bigserial primary key,
  owner      text not null,
  project    text not null default '',
  kind       text not null check (kind in ('save','capture','replay','import')),
  text       text not null,
  text_hash  text not null,
  created_at timestamptz not null default now(),
  unique (owner, text_hash)
)

fact (
  id                bigserial primary key,
  owner             text not null,
  entity_id         bigint not null references entity(id) on delete cascade,
  attribute         text not null,
  slot              text not null,
  value_text        text,
  value_entity_id   bigint references entity(id) on delete cascade,
  statement         text not null,
  quote             text not null,
  basis             text not null check (basis in ('stated','inferred')),
  source_id         bigint references source(id) on delete set null,
  embedding         vector(384),
  valid_from        timestamptz not null,
  valid_to          timestamptz,
  recorded_at       timestamptz not null default now(),
  last_confirmed_at timestamptz not null default now(),
  check (length(statement) <= 300)
)
create unique index fact_current_slot on fact (owner, entity_id, attribute, slot) where valid_to is null;

note (
  id         bigserial primary key,
  owner      text not null,
  entity_id  bigint not null references entity(id) on delete cascade,
  title      text not null,
  title_norm text not null,
  body       text not null check (length(body) <= 2000),
  source_id  bigint references source(id) on delete set null,
  embedding  vector(384),
  updated_at timestamptz not null default now(),
  unique (owner, entity_id, title_norm)
)

instruction (
  owner      text not null,
  slug       text not null,
  project    text not null default '',
  text       text not null check (length(text) <= 600),
  updated_at timestamptz not null default now(),
  primary key (owner, slug)
)

extraction_cache (
  key            text primary key,
  owner          text not null,
  model          text not null,
  prompt_version text not null,
  response       jsonb not null,
  tokens_in      int not null,
  tokens_out     int not null,
  created_at     timestamptz not null default now()
)

job (
  id         bigserial primary key,
  owner      text not null,
  kind       text not null check (kind in ('extract','replay')),
  payload    jsonb not null,
  status     text not null default 'queued' check (status in ('queued','running','done','failed')),
  attempts   int not null default 0,
  run_after  timestamptz not null default now(),
  error      text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
)
```

Kept from v1 unchanged: `project`, `account_settings`, `requests`.

### How the schema enforces the rules

- **`slot`** is `''` for one-valued attributes and the normalised value for many-valued ones.
  The partial unique index `fact_current_slot` therefore allows **one current value** for
  `atlas.tailscale_ip`, and one current row per value for `atlas.runs`. Duplicates are refused by
  Postgres, not detected by similarity.
- **`entity (owner, name_norm)`** unique plus **`entity_alias`** means `Postgres`/`PostgreSQL`/`pg`
  resolve to one row, and two concurrent jobs cannot both create `Grafana`.
- **"Current"** is one predicate everywhere: `valid_to is null`. There is no `archived_at`,
  `expired_at`, `invalid_at` or recall tier to combine.
- **History** is never deleted by a write: a newer value sets `valid_to` on the older row.

### Scope rule

Scope belongs to the **entity**, never chosen per save:

| Entity kind | Scope |
|---|---|
| person, organization, machine, network, place, technology | global (`project = ''`) |
| project, service | the project it belongs to, or global if shared (atlas's Caddy is global, continuum's `core-mcp` is project `continuum`) |

Facts and notes inherit the entity's scope. Instructions carry their own `project` (`''` = global).

## 5. Write path

```
text ──► source row (dedup by text_hash)
     ──► extraction (cached, one LLM call)
     ──► validate ──► resolve names ──► upsert in one transaction
```

```mermaid
flowchart TD
    A["Text arrives: memory_save, import, replay"] --> B["Store as a source, skip if the same hash exists"]
    B --> C{"Cached answer for this text, prompt and registry slice?"}
    C -->|yes| E["Validate"]
    C -->|no| D["One LLM call proposes entities, facts, notes, instructions"]
    D --> E
    E -->|"quote not found in the source"| X1["Drop the fact"]
    E -->|"entity name is an IP, date, path or sentence"| X2["Reject as an entity, keep as a value"]
    E -->|"value does not match the attribute type"| X3["Drop the fact"]
    E -->|"passes"| F["Resolve names through aliases"]
    F --> G["Upsert in one transaction"]
    G -->|"same value"| H1["Touch last_confirmed_at"]
    G -->|"one value allowed, new value"| H2["Close the old row, insert the new one"]
    G -->|"many values allowed, new value"| H3["Insert"]
```

### 5.1 Extraction contract

The rules and a few worked examples go in the system message. The input goes in a separate message
inside `<text>` tags. `kind`, `basis`, `scope` and `value_type` are fixed choices in the schema.
The model is called through the `openai` SDK, so any OpenAI-compatible endpoint works.

One structured call. Input: the source text, the reference time, and the **relevant registry
slice**: entities whose names or aliases appear in the text, their existing attributes, and the 30
most-used attributes. Each entity may also list `aliases`, and a fact with an unlisted attribute
carries a `value_type`. Output:

```json
{
  "entities":     [{"name": "atlas", "kind": "machine", "summary": "home server, Ubuntu 24.04"}],
  "facts":        [{"entity": "atlas", "attribute": "tailscale_ip", "value": "192.0.2.20",
                    "statement": "atlas's Tailscale IP is 192.0.2.20.",
                    "quote": "Tailscale IP 192.0.2.20", "basis": "stated",
                    "valid_from": null}],
  "notes":        [{"entity": "atlas", "title": "Echo Dot stereo streaming", "body": "…"}],
  "instructions": [{"slug": "no-code-comments", "text": "Never add comments…",
                    "quote": "never add comments", "scope": "global"}]
}
```

**Ending facts.** A second, smaller call runs only when there are current facts about something the
text names. The model gets them as a numbered list and returns the numbers the text says are no
longer true, each with a quote. It can only pick from the list, so it cannot invent a fact. Those
facts are closed (`valid_to`), unless they became true after the source's date. This is what lets
"we dropped MongoDB" end a many-valued fact. It is a separate call because asking the extraction
call to do it too made it get standing instructions wrong.

### 5.2 Validation (deterministic, rejects before writing)

1. `quote` must occur in the source text (whitespace-normalised). Otherwise the fact is dropped.
2. Entity `kind` must be in the fixed list. Names that parse as IP, port, URL, path, date or
   version, or that are longer than 6 words, are rejected as entities.
3. The value must match the attribute's `value_type`. New attributes get a type from the
   extractor and a cardinality from the seed list, defaulting to `many`.
4. `statement` ≤ 300 chars, note `body` ≤ 2,000 chars, instruction `text` ≤ 600 chars.
5. A deliberate save or replay of 80 characters or more that yields nothing is kept as a note on
   its closest entity, or on the project's own entity when none is found, so a missed extraction
   rarely loses knowledge.
6. Secrets are redacted before the text is stored or sent to the model. This catches known key
   formats and phrases such as "the password is …"; it is not a guarantee.
7. A fact value must appear in the source text (relations, dates and yes/no values excepted), so
   the model cannot make up a value. A value that was redacted is dropped.
8. An instruction needs a quote that appears in the source text.
9. An entity is created only if a fact or note refers to it, or the text gives it an alias. A
   relation whose target the model forgot to list creates that target, if the text names it.
10. `os`, `hostname`, `tailscale_ip` and `lan_ip` belong to a machine, never to software (a
    service or technology). Such a fact is rejected, and the model is asked once more with that
    reason. The attribute list in the prompt says the same.

A check belongs here only if it is true for any input. Wording problems are fixed in the prompt,
the schema or the examples, and measured with the evals (section 14). Rules written to fix one
example (a keyword list for instructions, flipping `runs_on`, a length cutoff for repeated notes)
were tried and removed: the evals showed they did nothing or did harm.

### 5.3 Name resolution (no LLM)

- Entities: `name_norm` → `entity_alias` → new entity. New aliases are added when the extractor
  says two names are the same thing in the same response, or when the user merges them.
- Attributes: snake_case, strip units, `attribute_alias`, seeded synonyms
  (`ip_address`→`ip`, `operating_system`→`os`, …).

### 5.4 Upsert rules (one transaction, `SELECT … FOR UPDATE` on the slot)

| Case | Action |
|---|---|
| Same entity, attribute, slot, same value | `last_confirmed_at = now()` |
| One-valued attribute, different value | close old (`valid_to = valid_from of new`), insert new |
| Many-valued attribute, value not present | insert |
| Text says a listed current fact no longer holds | close it (second call, section 5.1) |
| Inferred value against a stated current one | ignored |
| Note with same entity + title | replace body, keep id |
| Instruction with same slug | replace text |

A fact whose `valid_from` is **older** than the current row's (a replayed old source) is inserted
as already-closed history, never as current. That is what makes replaying v1 memories in date
order safe.

### 5.5 Cost controls

- **Cache:** key = `sha256(owner + model + prompt_version + project + source text)`. The registry
  slice is left out on purpose: it changes as entities are written, which would make every re-run
  miss. Re-runs of validation, resolution and upsert rules read from cache and cost nothing.
- **Budget guard:** before each call, sum `tokens_in + tokens_out` from `extraction_cache` for
  today; refuse above `CONTINUUM_LLM_DAILY_TOKENS` (default 2,000,000). The job is re-queued for
  the next day with `run_after`.
- **One call per source.** v1 used three to four (extract, glean, entity judge, edge judge).

## 6. Read path

One function, `recall(owner, query, project, recent, limits)`, serves the hook and the MCP tool.

```
1. match entities      exact alias/name match on query tokens + n-grams, then pg_trgm ≥ 0.6
2. session focus       if (1) found nothing: match entities in `recent` (last turns the plugin sends)
3. project anchor      the current project's entity is a weak anchor
4. collect facts       current facts on matched entities, plus relations between them
5. rank                facts linking ≥2 matched entities
                       > facts on one matched entity, by cosine to the query
                       stated > inferred; inferred never auto-injected
6. notes               titles of notes on matched entities (body on request)
7. fallback            nothing matched: vector search over entity cards, cutoff tuned on the eval
                       set (start 0.75), then step 4 for the hits
8. empty               still nothing: return nothing
```

```mermaid
flowchart TD
    P["Prompt, recent turns, current project"] --> M{"Names a known entity?"}
    M -->|yes| K["Collect current facts and note titles"]
    M -->|no| S{"Do the recent turns name one?"}
    S -->|yes| K
    S -->|no| V{"A close entity card by vector search?"}
    V -->|yes| K
    V -->|no| Z["Return nothing"]
    K --> R["Rank: links between named entities first, then stated facts by similarity"]
    R --> O["Output grouped by entity"]
```

Limits: the hook gets at most 8 facts and 3 note titles; `memory_search` gets 20 facts and 5 notes.
Output is grouped by entity:

```
atlas (machine): tailscale_ip = 192.0.2.20 · os = Ubuntu 24.04 · Caddy RUNS_ON atlas
Caddy (service): bind_ip = 192.0.2.20 · dns_mode = DNS-only Cloudflare A record
notes: atlas › security hardening 2026-10-31 · Caddy › Immich URL, Tailscale-only
```

Instructions are not searched. They are sent at session start, and again only when they change.

The server keeps **no per-session state**: focus is recomputed from `recent` on every call, and
"already shown" dedup moves to the plugin (section 10).

## 7. MCP tools

Names kept where possible so Claude.ai connectors and the plugin keep working.

| Tool | v2 behaviour |
|---|---|
| `memory_save(text, project)` | Creates a source and queues extraction. Returns at once with the job id. Instructions can be saved with `kind="instruction"` and a `slug` for an immediate, LLM-free write. |
| `memory_search(query, project, all_projects)` | `recall` with tool limits |
| `memory_history(entity)` | All facts for the entity including closed ones, newest first |
| `memory_forget(fact_id \| note_id \| instruction_slug)` | Closes a fact (`valid_to = now()`) or deletes a note/instruction |
| `memory_list_projects()` | Unchanged |

`memory_list` becomes an entity index for the project (`name (kind): n facts, m notes`).

## 8. HTTP surface

### Hooks (plugin → core-mcp)

| Endpoint | v2 |
|---|---|
| `POST /hook/context` | `recall` with hook limits; `session_start` returns instructions + project note. Same request shape. |
| `POST /hook/capture` | Queues a session's prompts and answers as one `extract` job with `source.kind = capture`. |

### Internal (backend → core-mcp)

| v2 endpoint | Returns or does |
|---|---|
| `/internal/entities` | Entities with fact and note counts, instructions, projects |
| `/internal/entity?id=` | One entity: every fact including ended ones, and its notes |
| `/internal/fact/forget`, `/internal/note/delete`, `/internal/instruction/delete` | End a fact, delete a note or instruction |
| `/internal/memory/import` | Queues extraction jobs |
| `/internal/lint` | Upkeep report (section 12) |
| `/internal/memory/stats` | Counts of entities, facts, notes, instructions, waiting and failed jobs |
| `/internal/graph` | Entities as nodes, current relation facts as edges |
| `/internal/prompt` | Paste-ready prompt: everything, chosen entities, or a search |
| `/internal/projects`, `/internal/project/delete` | Project list with entity counts, delete a project |
| `/internal/account/*`, `/internal/stats*`, `/internal/activity` | Kept |

The old memory routes and tools are gone, and nothing uses Redis.

## 9. Services and state

| v1 | v2 |
|---|---|
| Postgres + pgvector | Same, only store |
| Redis | Removed |
| arq `worker` container | Removed; a job loop inside `core-mcp` claims `job` rows with `FOR UPDATE SKIP LOCKED` |
| Redis session dedup + `hookseen` | Dedup moves to the plugin; `hookseen` becomes a `last_hook_at` column in `account_settings` |
| In-process request-log queue | Kept (losing a log line on crash is acceptable) |

LLM calls happen **outside** database transactions: extract first, then open one short
transaction for the upsert.

## 10. Plugin changes

- Keep a per-session `shown.json` in the plugin data folder: hashes of fact ids and note ids already
  injected. Send them as `exclude` in `/hook/context`; reset on `SessionStart`.
- Request and response shapes otherwise unchanged. Secret redaction unchanged.
- Version bump in `plugin.json` (CI requires it).

## 11. Frontend changes

The dashboard on this branch speaks v2 only, so it must be deployed together with the flag on.

| Page | v2 |
|---|---|
| Graph | Nodes are entities, edges are current relation facts. |
| Memory (was Entries) | Instructions, upkeep, and a searchable entity list. An entity shows its current facts, notes and ended facts. New and Import queue text to be filed. |
| Export | Everything, a search, or chosen entities. |
| Settings, Connections, Usage, Activity | Unchanged apart from counting entities. |

## 12. Upkeep (SQL only)

The dashboard runs the report when the Upkeep view is opened. There is no nightly job: the queries
are cheap and nothing changes without a person doing it.

- Attributes and entities whose names are near-duplicates (trigram ≥ 0.7).
- Entities with at most one fact and no notes.
- One-valued facts not confirmed in 180 days.

Merging from the dashboard is not built.

## 13. Replay of v1 data

```
python -m app.v2.replay [--owner ID] [--project NAME]... [--skip NAME]... [--apply]
```

Without `--apply` it only lists what would happen. Always-on memories of up to 600 characters become
instructions word for word; the rest are queued for extraction. Anything mentioning a password is
held back and listed.

v1 memories become v2 sources, replayed **in `updated_at` order**, so later values close earlier
ones (the atlas IP fixes itself: Oct 16 value closed by Oct 31).

1. **Privacy filter first.** The free OpenAI token tier requires sharing inputs and outputs with
   OpenAI. Default replay scope: global + personal projects only; work projects
   excluded unless explicitly included. Before any replay, remove any secrets held in memory text.
2. Resumable: one `replay` job per memory; the budget guard pauses at the daily cap and continues
   the next day.
3. Estimated cost: about 2k tokens per memory, about 1.1M tokens for all 520, within one day of the
   2.5M free nano/mini allowance. Re-runs after rule changes are free (cache).
4. v1 rules with `recall = always` (18 entries) are mapped to instructions without an LLM call.

## 14. Testing and evaluation

### Invariant tests (no LLM, run in CI)

- At most one current fact per one-valued slot after any sequence of upserts.
- A replayed older value never becomes current.
- Concurrent upserts of the same entity create one row.
- Rejected entity names: IPs, dates, paths, sentences.
- `quote` not in source → fact dropped.
- `recall` returns nothing for a prompt naming no known entity.
- Closed facts and `inferred` facts never appear in hook output.

### Extraction evals

`tests/evals/run.py`, kept locally and not in the repository, runs 48 made-up cases (`cases.json`) through the real write path against
a disposable database: 32 to tune against and 16 held back, whose failures are never printed. It
needs a model key and is not part of CI.

```bash
cd core-mcp && uv run python ../tests/evals/run.py --runs 2
```

Results on 2026-12-16 with `gpt-5.4-nano`, no reasoning, two runs:

| | Tuning cases passed | Held-back cases passed | Held-back fact recall |
|---|---|---|---|
| Before (one message, no examples) | 19, 18 of 32 | 10, 8 of 16 | 6, 5 of 11 |
| Now | 22, 26 of 32 | 14, 14 of 16 | 11, 10 of 11 |

`gpt-5.4-mini`, low reasoning, a retry that sends rejections back, and an extra prompt rule about
which thing owns a value were each tried and gave no clear gain.

The set then grew to 56 cases (36 tuning, 20 held back) with more wordings of "software was
reinstalled and the machine's address changed". Rule 10 above, averaged over four runs:

| | Tuning cases passed | Held-back cases passed | Held-back fact recall |
|---|---|---|---|
| Without it | 26.5 of 36 | 16.8 of 20 | 13.3 of 15 |
| With it | 27.3 of 36 | 16.5 of 20 | 13.0 of 15 |

The overall scores are level within noise. What it fixes: "reinstalled Tailscale on atlas, its IP
is now …" gave the new IP to Tailscale, so atlas kept the old one. It now ends correct in all four
runs.

The set then grew to 69 cases (44 tuning, 25 held back) with update sentences written by the
project owner, most of which say something stopped being true. Averaged over two runs:

| | Tuning cases passed | Held-back cases passed | Wrong instructions (tuning) |
|---|---|---|---|
| Before ending facts | 28.5 of 44 | 16.5 of 25 | 0.5 |
| Ending facts inside the extraction call | 30.5 of 44 | 19.5 of 25 | 4 |
| Ending facts in a second call (kept) | 30.5 of 44 | 16 of 25 | 0.5 |

Known failures: the extraction call does not see current facts, so "I moved everything to Postgres"
has no subject; small details such as a new disk are still stored; a version is sometimes given to
the machine instead of the software; an update that names nothing ("the smaller model") ends
nothing.

### Golden evaluation set

- 50 real prompts sampled from `requests` (`tool = 'hook/context'`, 1,383 available), each labelled
  with the facts that should come back; at least 15 should expect **nothing**.
- 30 source snippets labelled with expected facts, to measure extraction precision and recall
  against the cache.

### Metrics, v1 vs v2 on the same set

| Metric | Definition |
|---|---|
| Injection precision | relevant injected items / injected items |
| Empty-when-irrelevant | share of "expect nothing" prompts that inject nothing |
| Duplicate rate | current facts sharing a slot (must be 0) |
| Stale rate | one-valued slots with more than one current value (must be 0) |
| Context size | mean characters injected per prompt |

## 15. Phases

| # | Phase | Deliverable | Done when |
|---|---|---|---|
| 0 | Plan | This document, branch | Reviewed |
| 1 | Schema + store | Alembic revision with v2 tables; `app/memory/store.py` with every SQL statement; seed attributes | Invariant tests for upsert, uniqueness and history pass |
| 2 | Write path | `extract.py` (contract, cache, budget), `validate.py`, `resolve.py`, `upsert.py` | Extraction fixtures replay from cache; validation tests pass |
| 3 | Read path | `recall.py`, `render.py`; `/hook/context` | Recall invariants pass; output format fixed |
| 4 | Jobs | `jobs.py` loop in `core-mcp`; `memory_save` and imports enqueue v2 jobs | Saving works end-to-end locally without Redis |
| 5 | Replay + eval | Replay command; golden set; metrics report v1 vs v2 | Metrics table filled; v2 beats v1 on precision and context size |
| 6 | Surfaces | MCP tools, internal endpoints, backend routes, frontend pages | Dashboard usable on v2 data |
| 7 | Plugin | Client-side dedup, version bump | Plugin tests pass |
| 8 | Cutover | Flag removed; compose drops `redis` and `worker`; old modules deleted; `docs/architecture.md` rewritten. The old tables stay in the database as the source for the replay command | Old code gone |

Each phase was reviewable on its own.

Status: every phase is built and the cutover is done in code. The replay command copies standing
rules from the old tables (`--standing-only`, `--all-projects`, `--skip-project`). The golden set and
a scored comparison with the old system were not done. Session capture was dropped at cutover and
brought back in plugin 0.2.0, sending each exchange as it happens (see [architecture](architecture.md)).

## 16. Code layout

Prompts are Markdown files in `core-mcp/app/prompts/`, one per prompt, read once when the server
starts. Their text is part of the extraction cache key.

In `core-mcp/app/memory/`:

| Module | Responsibility |
|---|---|
| `store.py` | All SQL. Nothing else imports `pg`. |
| `registry.py` | Entity and attribute resolution, aliases, seed list |
| `extract.py` | Prompt, structured call, cache, budget guard |
| `validate.py` | Deterministic checks of an extraction |
| `upsert.py` | Write rules in one transaction |
| `recall.py` | Entity matching, focus, ranking, fallback |
| `render.py` | Text output for hook and tools |
| `jobs.py` | Job loop, retries |
| `hook.py`, `tools.py`, `routes.py` | Hook endpoints, MCP tools, internal endpoints |
| `replay.py` | Moving v1 memories to v2 |

Deleted at cutover: `memory/kg.py`, `edges.py`, `resolve.py`, `extract.py`, `search.py`,
`hook_session.py`, `links.py`, `capture.py`, `prompt.py`, `memory.py`, `taxonomy.py` (seed
list moves to `registry.py`), `worker.py`, `infra/redis.py`; dependencies `arq`, `redis`, `tenacity`
if unused. v1 is about 3,700 lines; v2's target is about 1,200.

## 17. Open decisions

1. Seed attribute list and the single-valued set (draft in phase 1, reviewed before phase 2).
2. Whether `service` entities default to global or to the current project when ambiguous.
3. Replay scope for work projects, given the OpenAI data-sharing setting.
4. Extraction model: `gpt-5.4-nano` (current) or `gpt-5.4-mini`, decided by phase 5 extraction metrics.
5. Whether Claude.ai users need a synchronous `memory_save` (wait for the job, up to a few seconds).

## 18. Explaining it

Draw these in order: the card index (3.1), the atlas example (3.3), life of a fact (3.6), then the
write path (5) and the read path (6).

- **What:** a temporal fact store for agent memory. Entities, typed attributes, validity intervals.
- **Why:** v1 let an LLM decide truth and identity after the fact; that produced duplicates, stale
  values and noise that each fix moved elsewhere.
- **How:** the LLM only extracts and must quote its source; the database enforces identity with
  unique keys and keeps history with `valid_from`/`valid_to`; retrieval starts from entities the
  user named, so unrelated keyword matches cannot appear.
- **Proof:** invariants that make duplicates and stale values impossible, plus a golden set of 50
  real prompts measuring precision before and after.
