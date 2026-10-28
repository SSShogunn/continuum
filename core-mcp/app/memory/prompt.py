import asyncio
import hashlib
import os

from . import hook_session, links, memory, search
from .embeddings import embed
from .hook_session import HookSession

HOOK_DIRECTIVE_LIMIT = int(os.environ.get("CONTINUUM_HOOK_DIRECTIVE_LIMIT", "12"))
HOOK_DIRECTIVE_BUDGET_CHARS = int(os.environ.get("CONTINUUM_HOOK_DIRECTIVE_BUDGET_CHARS", "2400"))
HOOK_DIRECTIVE_ENTRY_CHARS = int(os.environ.get("CONTINUUM_HOOK_DIRECTIVE_ENTRY_CHARS", "600"))
HOOK_QUERY_EXPAND_CHARS = int(os.environ.get("CONTINUUM_HOOK_QUERY_EXPAND_CHARS", "80"))
HOOK_RECENT_CHARS = int(os.environ.get("CONTINUUM_HOOK_RECENT_CHARS", "600"))
HOOK_LINK_FANOUT = int(os.environ.get("CONTINUUM_HOOK_LINK_FANOUT", "3"))
HOOK_FACT_LIMIT = int(os.environ.get("CONTINUUM_HOOK_FACT_LIMIT", "6"))
HOOK_ITEM_FLOOR = float(os.environ.get("CONTINUUM_HOOK_ITEM_FLOOR", "0.55"))
HOOK_ITEM_MARGIN = float(os.environ.get("CONTINUUM_HOOK_ITEM_MARGIN", "0.05"))
HOOK_CROSS_PROJECT_FLOOR = float(os.environ.get("CONTINUUM_HOOK_CROSS_PROJECT_FLOOR", "0.82"))
HOOK_CROSS_PROJECT_LIMIT = int(os.environ.get("CONTINUUM_HOOK_CROSS_PROJECT_LIMIT", "2"))


def scope_for(project: str) -> list[str]:
    return ["", project] if project else [""]


def _origin(e: dict, project: str) -> str:
    p = e.get("project", "")
    return "" if p in ("", project) else f" (from project {p})"


def _memory_block(e: dict) -> str:
    where = f" · {e['project']}" if e.get("project") else ""
    return f"## {e['name']} [{e['category']}{where}]\n{e['description']}\n\n{e['content']}"


def _memory_section(entries: list[dict]) -> str:
    return "\n\n---\n\n".join(_memory_block(e) for e in entries)


def _fact_lines(facts: list[dict], project: str = "") -> str:
    return "\n".join(
        f"- {f['source']} {f['predicate']} {f['target']}: {f['fact']} (from {f['episode_name']}){_origin(f, project)}"
        for f in facts
    )


async def build_full(owner: str, projects: list[str] | None = None) -> str:
    entries = await memory.list_full(owner, projects=projects)
    if not entries:
        return "No memory entries found."
    return "# Continuum Memory Export\n\n" + _memory_section(entries)


async def build_search(owner: str, query: str, top_k: int = 8, projects: list[str] | None = None) -> str:
    entries, facts = await asyncio.gather(
        memory.search(query, top_k=top_k, owner=owner, projects=projects),
        search.fact_search(owner, query, top_k=top_k, projects=projects),
    )
    parts = [f"# Continuum Memory Export — topic: {query}"]
    parts.append(
        "## Relevant memories\n\n" + (_memory_section(entries) if entries else "None found.")
    )
    parts.append("## Relevant facts\n\n" + (_fact_lines(facts) if facts else "None found."))
    return "\n\n".join(parts)


async def build_selection(owner: str, names: list[str], projects: list[str] | None = None) -> str:
    if not names:
        return "No memory entries selected."
    entries = await memory.list_by_names(names, owner=owner, projects=projects)
    if not entries:
        return "No memory entries found."
    return "# Continuum Memory Export — selected entries\n\n" + _memory_section(entries)


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind("\n"), cut.rfind(". "))
    if boundary > limit // 2:
        cut = cut[: boundary + 1]
    return cut.rstrip() + " […]"


def _directive_section(entries: list[dict]) -> str:
    """Render always-on entries with their actual rule text — a directive whose
    body is dropped isn't a rule, just a label. Newest first, so the most recently
    stated rules keep their full text when the budget runs out; everything past the
    budget degrades to a one-liner rather than being silently dropped, since a rule
    the model never sees is worse than one it has to look up."""
    full: list[str] = []
    brief: list[str] = []
    used = 0
    for e in entries:
        block = f"### {e['name']}\n{e['description']}\n{_truncate(e['content'], HOOK_DIRECTIVE_ENTRY_CHARS)}"
        if len(full) < HOOK_DIRECTIVE_LIMIT and used + len(block) <= HOOK_DIRECTIVE_BUDGET_CHARS:
            full.append(block)
            used += len(block)
        else:
            brief.append(f"- {e['name']}: {e['description']}")

    parts = ["## Standing rules — always apply, regardless of this message's topic"]
    parts.extend(full)
    if brief:
        kept: list[str] = []
        overflow = 0
        brief_used = 0
        for line in brief:
            if brief_used + len(line) <= HOOK_DIRECTIVE_BUDGET_CHARS:
                kept.append(line)
                brief_used += len(line)
            else:
                overflow += 1
        if kept:
            parts.append("Also in force (call memory_search for the full text):\n" + "\n".join(kept))
        if overflow:
            parts.append(f"(+{overflow} more standing rules — call memory_list to see them all)")
    return "\n\n".join(parts)


async def _linked_entries(
    entries: dict[str, dict], skip: set[str], owner: str, projects: list[str]
) -> list[dict]:
    """Entries reachable by one `[[wikilink]]` hop from something that already
    matched. The link graph is hand-curated — a link is a stronger statement of
    relatedness than embedding proximity — so one hop is worth more than pushing
    top_k higher, which just drags in the next-most-similar blob."""
    wanted: dict[str, str] = {}
    for source in entries.values():
        for target in links.extract_links(source["content"]):
            if target not in entries and target not in skip and target not in wanted:
                wanted[target] = source["name"]
    if not wanted:
        return []

    names = list(wanted)[:HOOK_LINK_FANOUT]
    rows = await memory.list_by_names(names, owner=owner, projects=projects)
    return [{**row, "linked_from": wanted[row["name"]]} for row in rows]


def directives_digest(directives: dict[str, dict]) -> str:
    """Changes whenever a standing rule is added, removed or edited."""
    h = hashlib.sha1()
    for name in sorted(directives):
        d = directives[name]
        h.update(f"{name}\0{d['description']}\0{d['content']}\0".encode("utf-8"))
    return h.hexdigest()


async def _directives(owner: str, projects: list[str]) -> dict[str, dict]:
    return {d["name"]: d for d in await memory.list_directives(owner, projects=projects)}


def _scope_note(project: str) -> str:
    if project:
        return f"[Continuum memory — project: {project} (+ global)]"
    return "[Continuum memory — global only: no project detected for this folder]"


def _fact_key(f: dict) -> str:
    return f"{f['source']}\0{f['predicate']}\0{f['target']}\0{f['fact']}"


async def build_session_start_context(
    owner: str,
    project: str = "",
    session: "HookSession | None" = None,
) -> dict:
    """Context for a SessionStart hook (startup, resume, clear, compaction).
    Standing rules are delivered here, once, instead of on every prompt; the
    session's record of what it has seen is reset, since compaction or /clear
    removed earlier injections from the model's view."""
    directives = await _directives(owner, scope_for(project))
    if session:
        await session.reset()
        await session.set_directives_digest(directives_digest(directives))
    parts = [_scope_note(project)]
    if directives:
        parts.append(_directive_section(list(directives.values())))
    return {"context": "\n\n".join(parts), "directives": list(directives)}


async def build_hook_context(
    owner: str,
    query: str,
    top_k: int = 3,
    project: str = "",
    recent: str | None = None,
    session: "HookSession | None" = None,
) -> dict:
    """Context for automatic per-message injection (e.g. a UserPromptSubmit hook).
    Returns None when nothing clears the relevance gate and no standing rules
    exist, so irrelevant turns inject nothing.

    Two tiers, deliberately rendered differently, because they fail in opposite
    directions. `recall="always"` entries are standing behavioral rules ("never do
    X unless explicitly asked") — they bypass the gate and the similarity ranking
    entirely and carry their full text, since a rule that only surfaces when it
    happens to embed near the current query isn't being enforced, and one that
    surfaces as a bare title isn't actionable. `recall="relevance"` entries are
    contextual facts — gated, ranked, and listed lean (names/descriptions and fact
    lines) because they ride on every message and the model can call
    memory_search itself for detail. `recall="manual"` entries
    never appear here at all.

    With a `session` (hooks that send a session id), nothing is repeated that
    this session has already been shown: standing rules are sent once — at
    SessionStart, or on the first prompt if that hook isn't installed — and
    again only if they change; memories and facts are sent the first time they
    match. Without one, every prompt gets everything, as before.

    `project` is the project resolved from the hook's folder. Global entries and
    that project's are searched together; other projects' entries surface only
    above HOOK_CROSS_PROJECT_FLOOR, labelled with where they came from.

    `recent` is the tail of the conversation. A short message is usually deictic
    ("do the same for the other one", "why?") and embeds nowhere near anything
    stored, so for those the recent turns are folded into the retrieval query —
    the current message stays first so it still dominates the ranking. Long
    messages carry their own signal and are left alone, since padding them with
    prior turns only blurs the query.

    The query is embedded once and reused for the gate and for every owner's
    memory and fact search. Past the gate, each semantic hit must clear
    HOOK_ITEM_FLOOR and sit within HOOK_ITEM_MARGIN of the best match of its kind.

    Returns the rendered context plus what went into it, so the caller can log
    which memories were actually injected."""
    in_scope = scope_for(project)

    retrieval_query = query
    expanded = False
    if recent and len(query) < HOOK_QUERY_EXPAND_CHARS:
        retrieval_query = f"{query}\n{recent[-HOOK_RECENT_CHARS:]}"
        expanded = True

    directives = await _directives(owner, in_scope)
    send_directives = bool(directives)
    directives_updated = False
    if session and directives:
        digest = directives_digest(directives)
        previous = await session.directives_digest()
        send_directives = previous != digest
        directives_updated = previous is not None and send_directives
        if send_directives:
            await session.set_directives_digest(digest)

    query_embedding = await embed(retrieval_query[:2000])
    best_memory, best_fact = await search.top_similarity(owner, query_embedding, in_scope)
    gate_passed = max(best_memory, best_fact) >= search.HOOK_RELEVANCE_GATE
    memory_floor = max(HOOK_ITEM_FLOOR, best_memory - HOOK_ITEM_MARGIN)
    fact_floor = max(HOOK_ITEM_FLOOR, best_fact - HOOK_ITEM_MARGIN)

    entries: dict[str, dict] = {}
    facts: dict[str, dict] = {}
    searches = [
        memory.search(
            retrieval_query, top_k=HOOK_CROSS_PROJECT_LIMIT, owner=owner, recall_in=["relevance"],
            exclude_projects=in_scope, query_embedding=query_embedding,
            min_similarity=HOOK_CROSS_PROJECT_FLOOR, lexical=False,
        ),
        search.fact_search(
            owner, retrieval_query, top_k=HOOK_CROSS_PROJECT_LIMIT, exclude_projects=in_scope,
            query_embedding=query_embedding, min_similarity=HOOK_CROSS_PROJECT_FLOOR, lexical=False,
        ),
    ]
    if gate_passed:
        searches += [
            memory.search(
                retrieval_query, top_k=top_k, owner=owner, recall_in=["relevance"], projects=in_scope,
                query_embedding=query_embedding, min_similarity=memory_floor,
            ),
            search.fact_search(
                owner, retrieval_query, top_k=HOOK_FACT_LIMIT, projects=in_scope,
                query_embedding=query_embedding, min_similarity=fact_floor,
            ),
        ]
    results = await asyncio.gather(*searches)
    cross_entries, cross_facts = results[0], results[1]
    scoped_entries, scoped_facts = (results[2], results[3]) if gate_passed else ([], [])
    for e in [*scoped_entries, *cross_entries]:
        if e["name"] not in entries or e["score"] > entries[e["name"]]["score"]:
            entries[e["name"]] = e
    for f in [*scoped_facts, *cross_facts]:
        key = _fact_key(f)
        if key not in facts or f["score"] > facts[key]["score"]:
            facts[key] = f
    for name in directives:
        entries.pop(name, None)
    entries = dict(sorted(entries.items(), key=lambda kv: kv[1]["score"], reverse=True)[:top_k])
    ranked_facts = sorted(facts.values(), key=lambda f: f["score"], reverse=True)[:HOOK_FACT_LIMIT]

    linked = await _linked_entries(entries, set(directives), owner, in_scope) if entries else []

    skipped_seen = 0
    if session:
        keyed = (
            [(hook_session.item_key("m", n), ("entry", n)) for n in entries]
            + [(hook_session.item_key("m", e["name"]), ("linked", e["name"])) for e in linked]
            + [(hook_session.item_key("f", _fact_key(f)), ("fact", _fact_key(f))) for f in ranked_facts]
        )
        unseen = await session.unseen([k for k, _ in keyed])
        skipped_seen = len(keyed) - len(unseen)
        keep = {ref for k, ref in keyed if k in unseen}
        entries = {n: e for n, e in entries.items() if ("entry", n) in keep}
        linked = [e for e in linked if ("linked", e["name"]) in keep]
        ranked_facts = [f for f in ranked_facts if ("fact", _fact_key(f)) in keep]
        await session.mark_seen(list(unseen))

    injected = {
        "directives": list(directives) if send_directives else [],
        "memories": list(entries),
        "linked": [e["name"] for e in linked],
        "facts": len(ranked_facts),
        "gate_passed": gate_passed,
        "project": project,
        "expanded": expanded,
        "skipped_seen": skipped_seen,
    }

    if not send_directives and not entries and not ranked_facts and not linked:
        return {"context": None, **injected}

    parts = [_scope_note(project)]
    if send_directives:
        section = _directive_section(list(directives.values()))
        if directives_updated:
            section = section.replace(
                "## Standing rules — always apply", "## Standing rules (updated this session) — always apply", 1
            )
        parts.append(section)
    if entries or ranked_facts or linked:
        related = ["## Possibly relevant to this message"]
        if ranked_facts:
            related.append(_fact_lines(ranked_facts, project))
        if entries:
            related.append(
                "\n".join(
                    f"- {e['name']} [{e['category']}]: {e['description']}{_origin(e, project)}"
                    for e in entries.values()
                )
            )
        if linked:
            related.append(
                "\n".join(
                    f"- {e['name']} [{e['category']}] (linked from {e['linked_from']}): {e['description']}"
                    for e in linked
                )
            )
        scope_arg = f'project="{project}"' if project else 'project="global"'
        related.append(f"(call memory_search with {scope_arg} for full detail if needed)")
        parts.append("\n\n".join(related))
    return {"context": "\n\n".join(parts), **injected}


async def build_entity(owner: str, entity: str, projects: list[str] | None = None) -> str:
    result = await search.graph_search(owner, entity, projects=projects)
    if result is None:
        return "No entity found matching that name."
    node = result["node"]
    lines = [f"# Continuum Memory Export — entity: {node['name']}", ""]
    lines.append(f"{node['name']} ({node['type']})" + (f": {node['summary']}" if node["summary"] else ""))
    if not result["edges"]:
        lines.append("(no current relationships)")
    for e in result["edges"]:
        if e["outgoing"]:
            lines.append(f"- {e['predicate']} → {e['target']}: {e['fact']} (from {e['episode_name']})")
        else:
            lines.append(f"- {e['source']} {e['predicate']} → (this): {e['fact']} (from {e['episode_name']})")
    return "\n".join(lines)
