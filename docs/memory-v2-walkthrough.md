# Continuum memory v2: walkthrough

A guided tour of how memory works, in the order you would explain it. `memory-v2-plan.md` is the full design and schema; this file is the story and the code map.

## 1. The 30-second version

Continuum remembers things for an AI assistant across sessions. v2 stores memory as **facts about things, each with the time it was true**, plus **notes** (decisions and how-tos with their reasons) and **instructions** (standing rules).

The one idea to repeat: **the LLM only proposes; plain code decides.** The model turns text into candidate facts. Deterministic code checks them, removes duplicates, closes outdated values and writes to the database. Nothing the model says is trusted until it passes those checks.

## 2. Why it was rebuilt

v1 stored loose text blobs and a graph the LLM built on its own. Every fix created a new problem.

| v1 problem | What caused it | v2 answer |
|---|---|---|
| Flat search scores | One similarity search over everything | Start from the things the prompt names, return their facts |
| Duplicates | No uniqueness rule | One entity per name per owner, one slot per fact |
| Stale facts | Old value lived inside an old blob | A newer value closes the older one; history is kept |
| Junk graph | Values and sentences became nodes | Only real things are entities; IPs, ports, dates are values |
| Long entries | The blob was the unit of storage | One short fact per claim; long reasoning goes to a note |

## 3. The data model in one picture

```mermaid
flowchart LR
    SRC["Source<br/>raw text that came in"]
    ENT(["Entity<br/>a thing: machine, service, project"])
    FACT["Fact<br/>entity + attribute + value<br/>valid_from / valid_to"]
    NOTE["Note<br/>decision or how-to with reasons"]
    INST["Instruction<br/>standing rule"]
    SRC --> FACT
    SRC --> NOTE
    SRC --> INST
    ENT --> FACT
    ENT --> NOTE
    FACT -->|"value is another entity = a relation"| ENT
```

- **Entity**: something that can have more than one fact about it. Never an IP, port, date, version, path or sentence.
- **Attribute**: a named property. It is either single-valued (`os`, `tailscale_ip`: a new value replaces the old) or multi-valued (`uses`, `port`: values stack).
- **Fact**: one value of one attribute of one entity, with a one-sentence statement, the exact quote it came from, and `valid_from` / `valid_to`.
- **Note** is attached to an entity. **Instruction** belongs to no entity.

## 4. Write path: what happens when you save

Entry points: the `memory_save` tool, the session-end capture from the plugin, the dashboard import, and the replay command for old memories. All of them queue a job; the work happens in the background.

```mermaid
flowchart TD
    A["text arrives"] --> B["redact secrets"]
    B --> C["store as a Source<br/>deduplicated by hash"]
    C --> D["extraction call (LLM)<br/>cached, daily token budget"]
    D --> E["validate (plain code)"]
    E --> F["ended-facts call (LLM)<br/>which current facts no longer hold"]
    F --> G["one database transaction"]
    G --> H["resolve entities<br/>put facts, close ended facts<br/>put notes and instructions"]
```

Step by step, with the file:

1. **Queue** (`jobs.py`). A row in a Postgres `job` table. A loop claims one job with `FOR UPDATE SKIP LOCKED`, so two workers never take the same job. Failures retry up to 3 times with growing delays. If the daily token budget is used up, the job is moved to 00:05 UTC the next day without counting as a failure. Long captures are split into chunks of about 6000 characters.
2. **Redact** (`validate.redact`). Private keys, tokens, `Bearer` values, passwords in URLs and `password = ...` patterns become `[redacted]` before anything is stored or sent to the model.
3. **Extract** (`extract.py`). One structured call to the model (`openai` SDK with `instructor`, model `gpt-5.4-nano`, no extended reasoning). The prompt lists the known attributes, the entities already known in the text, a reference date and a few examples. The answer is cached by a hash of prompt and model, so repeating a text costs nothing. The daily token count is checked before each call.
4. **Validate** (`validate.py`). Every proposed item is checked, and anything that fails is dropped and listed as rejected:
   - the `quote` must appear in the source text, and so must the value (so the model cannot invent a value)
   - the entity must exist, and its name must look like a name (no IPs, URLs, paths, dates, more than 6 words)
   - the value must match the attribute type (an `ip` must parse as an IP, a `port` must be 1 to 65535, and so on) and be at most 200 characters
   - machine facts (OS, hostname, IPs) cannot belong to software; if the model does that, it is asked once more with the rejection reason
   - a note needs an existing entity; an instruction needs a quote showing the user actually asked for it
5. **Ended facts** (`find_ended`). A second, separate call is shown the current facts for the entities in the text, numbered, and picks the numbers that the new text says are no longer true. It is separate because mixing "extract" and "end" in one call made the model confuse instructions with endings. Its answers are also checked against a quote in the source.
6. **Write** (`upsert.py`, `store.py`). The LLM calls finish *before* the transaction opens, so no database lock is held during a slow network call. Inside one transaction, with an advisory lock per owner:
   - entities are matched by name or alias, otherwise created
   - `put_fact` decides the outcome for each fact: `confirmed` (same value seen again), `superseded` (a newer value closed the older one), `history` (an older fact arrived late and is slotted into the past), `ignored` (duplicate, or an inferred fact that would override a stated one), or `inserted`
   - ended facts are closed at the reference date
   - notes and instructions are saved
7. **Fallback**. If nothing at all was kept and the text is at least 80 characters (and it is not a session capture), the text is saved as a note on the first entity found. Known gap: if the model found no entity, there is nothing to attach to and the text is not stored (see section 9).

## 5. Read path: what happens when you ask

`recall.py` is entity first.

```mermaid
flowchart TD
    Q["prompt or search query"] --> N{"names a known entity?"}
    N -->|yes| S["those entities are the seeds"]
    N -->|no| R{"recent conversation names one?"}
    R -->|yes| S
    R -->|no| V["nearest entity cards by embedding"]
    V --> S
    S --> F["their current facts, ranked"]
    S --> T["their notes, ranked"]
```

- The result is always *about* something you mentioned, which is what removes the flat-score noise.
- Two limits: the **hook** (automatic, before each prompt) returns up to 8 stated facts and 3 notes. The **tool** (`memory_search`) returns up to 20 facts and 5 notes, including inferred ones.
- Visibility: global entities plus the current project, unless `all_projects` is set.
- `hook.py`: on session start it returns the instructions plus the project entity's facts. On each prompt it returns relevant facts, and repeats instructions only when they changed (a digest is compared). The plugin remembers what it already showed in the session and sends it back as `exclude`, so the same fact is not injected twice.

MCP tools exposed (`tools.py`): `memory_save`, `memory_search`, `memory_history` (every fact about one thing, including ended ones), `memory_forget`, `memory_list`, `memory_list_projects`, `memory_context`, `session_summary`, `load_context`.

## 6. How "what changed and when" works

Facts are never edited or deleted by a write. Example, single-valued `os` for a machine:

```mermaid
stateDiagram-v2
    [*] --> Current: "runs Ubuntu" (valid_from set)
    Current --> Current: same value again, last_confirmed_at updated
    Current --> Closed: "now runs Debian" closes it (valid_to set)
    Closed --> [*]: kept as history
```

`memory_history` and the dashboard show the closed ones. This is the "track what I did when" part of the goal. The "why" lives in notes.

## 7. Design decisions you can defend

| Decision | Reason | Trade-off |
|---|---|---|
| Postgres only (pgvector for similarity, a table for jobs) | One system to run and explain; no Redis, no separate worker, no graph database | Graph queries are plain SQL joins, fine at this size |
| LLM proposes, code decides | Models invent and drift; code checks are deterministic and testable | More validation code, some good facts rejected |
| Quote and value must be in the source | The cheapest reliable guard against invented facts | Paraphrased values are rejected for most types |
| Time on every fact | Stale facts and history are the same mechanism | Slightly more complex write |
| LLM calls outside transactions | A slow call never holds a database lock | The extraction can be slightly stale by the time it writes |
| Separate ended-facts call | One call doing both confused instructions with endings | One extra small call |
| Extraction cache + daily token budget | Repeated text is free; cost has a ceiling | Budget can delay jobs to the next day |
| Small model (`gpt-5.4-nano`) | Free daily tokens. A larger model was tried on the same eval and was only modestly better (dev 35/44 vs 32; holdout 20/25 vs 16 on an earlier 69-case set) | More noise from the small model |
| Prompt fixes only if the eval improves | Earlier prompt patches fixed one case and broke another | Some known failures are left alone |

## 8. How it was tested

- `core-mcp/tests`: 174 unit tests on the database layer, validation and routes, with a fake model.
- `core-mcp/evals`: 74 text cases with expected facts, split into **dev** (47, visible, used to tune) and **holdout** (27, failures never printed, used to check we did not overfit). It reports pass count, fact recall, fact precision, wrong notes, wrong instructions and secret leaks.
- Latest full run (small model, one run): dev 30/47, holdout 18/27, no leaks. Changes were kept only when they helped or removed a problem by construction.
- Replay of 20 real older memories: 45 current facts, 4 notes, 13 instructions. Specific values (ports, versions, URLs) and rules came out well. Noise too: some `status` values that are really sentences, a few invented attributes with long values, and 8 of the 20 memories stored nothing.

## 9. Honest limits (say these before the interviewer finds them)

- The small model adds noise: invented one-off attributes, `status` used as a dumping ground, occasional wrong attribute reuse.
- A decision with a rationale but no named thing in it can be lost. The model returns no entity, so the fallback note has nothing to attach to. A fix needs notes that can exist without an entity, which touches the schema, recall and the dashboard, so it was left out.
- Instructions are not linked to the text they came from, and two near-duplicate rules can both be stored.
- The dashboard was built and type-checked but has had little manual use. v1 still serves production until the cutover.

## 10. Questions you may get

**Why not just use a vector database over text?** Similarity search over blobs returns flat, unrelated hits and cannot tell what is current. Facts with entities and time give exact answers like "what port is X on now".

**Why not a graph database?** The graph here is small and always read from a known starting entity, so joins on two tables are enough, and one fewer system to run.

**How do you stop the model inventing facts?** The quote and the value must appear in the source, the type must match, and secrets are removed before the call.

**What if two facts conflict?** For single-valued attributes the newer one closes the older, and the older stays as history. For multi-valued attributes both stay. An inferred fact never overrides a stated one.

**What happens if the model is down or the budget is gone?** Jobs retry with backoff; budget exhaustion defers jobs to the next day. Saving never blocks the assistant because the work is queued.

**What would you do next?** Notes without an entity, a stricter rule against invented attributes, merging duplicate instructions, and a golden set built from real prompts.

## 11. Where things are

| File (`core-mcp/app/v2`) | Job |
|---|---|
| `registry.py` | Known attributes, single or multi-valued, aliases |
| `extract.py` | The model calls, prompt, cache, token budget |
| `validate.py` | Secret redaction and every check on model output |
| `resolve.py` | Matches proposed entities to existing ones |
| `upsert.py` | The whole write path, `ingest` |
| `store.py` | All SQL, including `put_fact` and the job queue |
| `jobs.py` | Queue loop, retries, chunking |
| `recall.py` | Entity-first retrieval |
| `hook.py`, `render.py` | What the plugin injects and how it is formatted |
| `tools.py`, `routes.py` | MCP tools and internal endpoints used by the backend |
| `replay.py` | Moves old v1 memories into v2 |
