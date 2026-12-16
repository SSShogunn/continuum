import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ALL_PROJECTS, GLOBAL, projectLabel, useProject } from "@/lib/project-context";
import { useTheme } from "@/lib/theme-context";
import { useApiClient } from "@/lib/api-client";
import { MemoryMarkdown } from "@/lib/markdown";
import { cn, relativeTime } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Page } from "@/components/page";
import { EmptyState, ErrorState } from "@/components/states";
import { Skeleton } from "@/components/ui/skeleton";
import { entityColor } from "@/components/graph/entity-palette";
import { ArrowLeft, Database, Pin, Plus, Search, Trash2, Upload, Wrench } from "lucide-react";

interface Entity {
  id: number;
  name: string;
  kind: string;
  project: string;
  summary: string;
  facts: number;
  notes: number;
}

interface Instruction {
  slug: string;
  project: string;
  text: string;
}

interface Fact {
  id: number;
  attribute: string;
  value: string;
  statement: string;
  basis: "stated" | "inferred";
  valid_from: string;
  valid_to: string | null;
}

interface Note {
  id: number;
  title: string;
  body: string;
}

interface EntityPage {
  entity: Entity;
  facts: Fact[];
  notes: Note[];
}

interface Upkeep {
  similar_attributes: { first: string; second: string }[];
  similar_entities: { first: string; second: string }[];
  thin_entities: { id: number; name: string }[];
  stale_facts: { id: number; entity: string; attribute: string; value: string }[];
}

type Selection = { type: "entity"; id: number } | { type: "instructions" } | { type: "upkeep" } | null;

interface Removal {
  title: string;
  detail: string;
  path: string;
  body: Record<string, unknown>;
}

function label(attribute: string) {
  return attribute.replace(/_/g, " ");
}

export default function MemoryPage() {
  const api = useApiClient();
  const { project, refreshProjects } = useProject();
  const { resolvedTheme } = useTheme();

  const [entities, setEntities] = useState<Entity[]>([]);
  const [instructions, setInstructions] = useState<Instruction[]>([]);
  const [pending, setPending] = useState(0);
  const [failed, setFailed] = useState(0);
  const [loadedProject, setLoadedProject] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [page, setPage] = useState<EntityPage | null>(null);
  const [upkeep, setUpkeep] = useState<Upkeep | null>(null);
  const [search, setSearch] = useState("");
  const [removal, setRemoval] = useState<Removal | null>(null);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const loading = loadedProject !== project && error === null;
  const target = project === ALL_PROJECTS ? GLOBAL : project;
  const entityId = selection?.type === "entity" ? selection.id : null;

  const refresh = useCallback(async () => {
    const [list, stats] = await Promise.all([
      api.get<{ entities: Entity[]; instructions: Instruction[] }>(
        `/api/memory?project=${encodeURIComponent(project)}`
      ),
      api.get<{ pending_jobs: number; failed_jobs: number }>("/api/memory/stats"),
    ]);
    setEntities(list.entities);
    setInstructions(
      list.instructions.filter((i) => project === ALL_PROJECTS || i.project === GLOBAL || i.project === project)
    );
    setPending(stats.pending_jobs);
    setFailed(stats.failed_jobs);
    setError(null);
    setLoadedProject(project);
  }, [api, project]);

  useEffect(() => {
    setSelection(null);
    refresh().catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, [refresh]);

  const loadEntity = useCallback(
    async (id: number) => setPage(await api.get<EntityPage>(`/api/memory/entity?id=${id}`)),
    [api]
  );

  useEffect(() => {
    setPage(null);
    if (entityId !== null) loadEntity(entityId).catch(() => setSelection(null));
  }, [entityId, loadEntity]);

  useEffect(() => {
    if (selection?.type !== "upkeep") return;
    api.get<Upkeep>("/api/memory/lint").then(setUpkeep);
  }, [selection, api]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return entities.filter((e) => !q || `${e.name}\n${e.kind}\n${e.summary}`.toLowerCase().includes(q));
  }, [entities, search]);

  async function remove() {
    if (!removal) return;
    setBusy(true);
    try {
      await api.post(removal.path, removal.body);
      await refresh();
      if (entityId !== null) await loadEntity(entityId);
    } catch (e) {
      setMessage(`Error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRemoval(null);
      setBusy(false);
    }
  }

  async function importMemories(memories: unknown[]) {
    setBusy(true);
    setMessage(null);
    try {
      const data = await api.post<{ imported: number; skipped: unknown[] }>(
        `/api/memory/import?project=${encodeURIComponent(target)}`,
        { memories }
      );
      setMessage(
        `Queued ${data.imported} to be filed.` + (data.skipped.length ? ` Skipped ${data.skipped.length}.` : "")
      );
      setAdding(false);
      setDraft("");
      await Promise.all([refresh(), refreshProjects()]);
    } catch (e) {
      setMessage(`Error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  }

  async function importFile(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const memories = Array.isArray(parsed) ? parsed : parsed.memories;
      if (!Array.isArray(memories)) throw new Error("Expected an array of memories, or { memories: [...] }.");
      await importMemories(memories);
    } catch (e) {
      setMessage(`Error: ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  const current = page?.facts.filter((f) => f.valid_to === null) ?? [];
  const ended = page?.facts.filter((f) => f.valid_to !== null) ?? [];

  const row = (active: boolean) =>
    cn("w-full border-b px-4 py-3 text-left transition-colors", active ? "bg-accent" : "hover:bg-accent/50");

  return (
    <>
      <Page
        title="Memory"
        description={
          loading
            ? "Loading…"
            : `${entities.length} entit${entities.length === 1 ? "y" : "ies"} · ${projectLabel(project)}` +
              (pending ? ` · ${pending} waiting to be filed` : "") +
              (failed ? ` · ${failed} failed` : "")
        }
        icon={Database}
        fill
        bleed
        actions={
          <>
            <div className="relative hidden sm:block">
              <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter…"
                className="h-8 w-40 pl-8"
              />
            </div>
            <input ref={fileInput} type="file" accept="application/json" className="hidden" onChange={importFile} />
            <Button
              variant="outline"
              size="sm"
              className="hidden md:inline-flex"
              onClick={() => fileInput.current?.click()}
              disabled={busy}
            >
              <Upload />
              Import
            </Button>
            <Button size="sm" onClick={() => setAdding(true)}>
              <Plus />
              New
            </Button>
          </>
        }
      >
        {message && (
          <div className="shrink-0 border-b bg-muted/40 px-6 py-2 text-xs text-muted-foreground">{message}</div>
        )}

        {error ? (
          <ErrorState
            title="Couldn't load memory"
            description={error}
            action={
              <Button size="sm" variant="outline" onClick={() => refresh()}>
                Try again
              </Button>
            }
          />
        ) : loading ? (
          <div className="w-full shrink-0 lg:w-[360px] lg:border-r">
            {Array.from({ length: 9 }).map((_, i) => (
              <div key={i} className="space-y-2 border-b px-4 py-3">
                <Skeleton className="h-3.5" style={{ width: `${45 + ((i * 17) % 40)}%` }} />
                <Skeleton className="h-3 w-full max-w-56" />
              </div>
            ))}
          </div>
        ) : (
          <div className="flex min-h-0 flex-1">
            <div
              className={cn(
                "w-full shrink-0 overflow-y-auto border-r lg:block lg:w-[360px]",
                selection ? "hidden" : "block"
              )}
            >
              <button
                className={row(selection?.type === "instructions")}
                onClick={() => setSelection({ type: "instructions" })}
              >
                <span className="flex items-center gap-2 text-sm font-medium">
                  <Pin className="size-3.5 text-muted-foreground" />
                  Instructions
                  <span className="ml-auto text-xs text-muted-foreground tabular-nums">{instructions.length}</span>
                </span>
              </button>
              <button className={row(selection?.type === "upkeep")} onClick={() => setSelection({ type: "upkeep" })}>
                <span className="flex items-center gap-2 text-sm font-medium">
                  <Wrench className="size-3.5 text-muted-foreground" />
                  Upkeep
                </span>
              </button>
              {filtered.map((e) => (
                <button
                  key={e.id}
                  className={row(entityId === e.id)}
                  onClick={() => setSelection({ type: "entity", id: e.id })}
                >
                  <span className="flex items-center gap-2">
                    <span
                      className="size-2 shrink-0 rounded-full"
                      style={{ backgroundColor: entityColor(e.kind, resolvedTheme) }}
                    />
                    <span className="truncate text-sm font-medium">{e.name}</span>
                    {project === ALL_PROJECTS && (
                      <Badge variant="outline" className="ml-auto px-1.5 py-0 font-mono text-[10px]">
                        {projectLabel(e.project)}
                      </Badge>
                    )}
                  </span>
                  <span className="mt-1 block text-xs text-muted-foreground">
                    {e.kind} · {e.facts} fact{e.facts === 1 ? "" : "s"} · {e.notes} note{e.notes === 1 ? "" : "s"}
                  </span>
                </button>
              ))}
              {filtered.length === 0 && (
                <p className="p-4 text-sm text-muted-foreground">
                  {search ? `Nothing matches "${search}".` : `Nothing filed in ${projectLabel(project)} yet.`}
                </p>
              )}
            </div>

            <div className={cn("min-w-0 flex-1 overflow-y-auto lg:block", selection ? "block" : "hidden")}>
              {selection === null ? (
                <EmptyState icon={Database} title="Pick something to read" />
              ) : (
                <div className="w-full max-w-3xl space-y-8 p-6">
                  <Button variant="ghost" size="sm" className="-ml-2 lg:hidden" onClick={() => setSelection(null)}>
                    <ArrowLeft />
                    Back
                  </Button>

                  {selection.type === "instructions" && (
                    <section className="space-y-3">
                      <h2 className="text-lg font-semibold">Instructions</h2>
                      {instructions.length === 0 && (
                        <p className="text-sm text-muted-foreground">No standing instructions saved.</p>
                      )}
                      {instructions.map((i) => (
                        <div key={i.slug} className="flex items-start gap-3 rounded-md border px-3 py-2">
                          <div className="min-w-0 flex-1">
                            <p className="text-sm break-words">{i.text}</p>
                            <p className="mt-1 font-mono text-[11px] text-muted-foreground">
                              {i.slug} · {projectLabel(i.project)}
                            </p>
                          </div>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label="Delete instruction"
                            onClick={() =>
                              setRemoval({
                                title: "Delete this instruction?",
                                detail: i.text,
                                path: "/api/memory/instruction/delete",
                                body: { slug: i.slug },
                              })
                            }
                          >
                            <Trash2 />
                          </Button>
                        </div>
                      ))}
                    </section>
                  )}

                  {selection.type === "upkeep" && (
                    <section className="space-y-4">
                      <h2 className="text-lg font-semibold">Upkeep</h2>
                      <p className="text-sm text-muted-foreground">
                        Things worth a look. Nothing here changes on its own.
                      </p>
                      {upkeep === null ? (
                        <Skeleton className="h-24 w-full" />
                      ) : (
                        (
                          [
                            [
                              "Entities with similar names",
                              upkeep.similar_entities.map((s) => `${s.first} / ${s.second}`),
                            ],
                            [
                              "Attributes with similar names",
                              upkeep.similar_attributes.map((s) => `${s.first} / ${s.second}`),
                            ],
                            ["Entities with almost nothing on them", upkeep.thin_entities.map((t) => t.name)],
                            [
                              "Facts not confirmed in 180 days",
                              upkeep.stale_facts.map((f) => `${f.entity} ${label(f.attribute)}: ${f.value}`),
                            ],
                          ] as const
                        ).map(([title, items]) => (
                          <div key={title}>
                            <h3 className="text-sm font-medium">
                              {title} ({items.length})
                            </h3>
                            <ul className="mt-1 space-y-0.5 text-sm text-muted-foreground">
                              {items.map((item, index) => (
                                <li key={index}>{item}</li>
                              ))}
                            </ul>
                          </div>
                        ))
                      )}
                    </section>
                  )}

                  {selection.type === "entity" && page === null && <Skeleton className="h-40 w-full" />}

                  {selection.type === "entity" && page !== null && (
                    <>
                      <header>
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-lg font-semibold break-words">{page.entity.name}</h2>
                          <Badge variant="secondary">{page.entity.kind}</Badge>
                          <Badge variant="outline" className="font-mono">
                            {projectLabel(page.entity.project)}
                          </Badge>
                        </div>
                        {page.entity.summary && (
                          <p className="mt-2 text-sm text-muted-foreground">{page.entity.summary}</p>
                        )}
                      </header>

                      <section className="space-y-2">
                        <h3 className="text-sm font-semibold">Facts</h3>
                        {current.length === 0 && <p className="text-sm text-muted-foreground">No current facts.</p>}
                        {current.map((f) => (
                          <div key={f.id} className="flex items-start gap-3 rounded-md border px-3 py-2">
                            <div className="min-w-0 flex-1">
                              <p className="text-sm break-words">
                                <span className="text-muted-foreground">{label(f.attribute)}:</span> {f.value}
                              </p>
                              <p className="mt-1 text-xs text-muted-foreground">
                                {f.statement} · since {relativeTime(f.valid_from)}
                                {f.basis === "inferred" && " · inferred"}
                              </p>
                            </div>
                            <Button
                              variant="ghost"
                              size="icon"
                              aria-label="Mark as no longer true"
                              onClick={() =>
                                setRemoval({
                                  title: "Mark this as no longer true?",
                                  detail: f.statement,
                                  path: "/api/memory/fact/forget",
                                  body: { fact_id: f.id },
                                })
                              }
                            >
                              <Trash2 />
                            </Button>
                          </div>
                        ))}
                      </section>

                      {page.notes.length > 0 && (
                        <section className="space-y-2">
                          <h3 className="text-sm font-semibold">Notes</h3>
                          {page.notes.map((n) => (
                            <article key={n.id} className="rounded-md border px-3 py-2">
                              <div className="flex items-center gap-3">
                                <h4 className="min-w-0 flex-1 truncate text-sm font-medium">{n.title}</h4>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  aria-label="Delete note"
                                  onClick={() =>
                                    setRemoval({
                                      title: "Delete this note?",
                                      detail: n.title,
                                      path: "/api/memory/note/delete",
                                      body: { note_id: n.id },
                                    })
                                  }
                                >
                                  <Trash2 />
                                </Button>
                              </div>
                              <div className="space-y-2 text-sm">
                                <MemoryMarkdown content={n.body} />
                              </div>
                            </article>
                          ))}
                        </section>
                      )}

                      {ended.length > 0 && (
                        <section className="space-y-1">
                          <h3 className="text-sm font-semibold">No longer true</h3>
                          {ended.map((f) => (
                            <p key={f.id} className="text-xs text-muted-foreground">
                              <span className="line-through">
                                {label(f.attribute)}: {f.value}
                              </span>{" "}
                              · ended {relativeTime(f.valid_to!)}
                            </p>
                          ))}
                        </section>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </Page>

      <Dialog open={removal !== null} onOpenChange={(open) => !open && setRemoval(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{removal?.title}</DialogTitle>
            <DialogDescription className="break-words">{removal?.detail}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRemoval(null)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={remove} disabled={busy}>
              Confirm
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add to memory</DialogTitle>
            <DialogDescription>
              Write plain sentences. They are filed into {projectLabel(target)} in the background.
            </DialogDescription>
          </DialogHeader>
          <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} className="min-h-40" />
          <DialogFooter>
            <Button variant="outline" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button onClick={() => importMemories([{ content: draft }])} disabled={busy || !draft.trim()}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
