import { useEffect, useState } from "react";
import { projectLabel, useProject } from "@/lib/project-context";
import { useApiClient } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Page } from "@/components/page";
import { Skeleton } from "@/components/ui/skeleton";
import { FileOutput } from "lucide-react";

interface Entity {
  id: number;
  name: string;
  kind: string;
  summary: string;
}

type Mode = "all" | "search" | "select";

export default function ExportPage() {
  const api = useApiClient();
  const { project } = useProject();
  const [mode, setMode] = useState<Mode>("all");

  const [entities, setEntities] = useState<Entity[]>([]);
  const [entitiesLoaded, setEntitiesLoaded] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const [query, setQuery] = useState("");

  const [output, setOutput] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [copied, setCopied] = useState(false);

  const [loadedProject, setLoadedProject] = useState(project);
  if (project !== loadedProject) {
    setLoadedProject(project);
    setEntitiesLoaded(false);
    setSelected(new Set());
    setOutput(null);
  }

  useEffect(() => {
    if (mode === "select" && !entitiesLoaded) {
      api
        .get<{ entities: Entity[] }>(`/api/memory?project=${encodeURIComponent(project)}`)
        .then((data) => {
          setEntities(data.entities);
          setEntitiesLoaded(true);
        });
    }
  }, [mode, project, entitiesLoaded, api]);

  function toggleSelected(name: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  async function generate() {
    setGenerating(true);
    setOutput(null);
    try {
      const body: Record<string, unknown> = { project, mode };
      if (mode === "search") body.query = query;
      if (mode === "select") body.names = Array.from(selected);

      const data = await api.post<{ prompt: string }>("/api/memory/prompt", body);
      setOutput(data.prompt);
    } catch (e) {
      setOutput(`Error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setGenerating(false);
    }
  }

  async function copy() {
    if (!output) return;
    await navigator.clipboard.writeText(output);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  const canGenerate =
    mode === "all" ||
    (mode === "search" && query.trim().length > 0) ||
    (mode === "select" && selected.size > 0);

  return (
    <Page
      title="Export prompt"
      description="Build a paste-ready prompt from your memory"
      icon={FileOutput}
      width="content"
    >
      <div className="space-y-8">
      <p className="max-w-prose text-sm text-muted-foreground">
        Assemble what Continuum knows into a plain-text prompt you can paste into
        any AI tool, without connecting Continuum via MCP.
      </p>

      <Tabs value={mode} onValueChange={(v) => setMode(v as Mode)}>
        <TabsList>
          <TabsTrigger value="all">Full dump</TabsTrigger>
          <TabsTrigger value="search">Topic search</TabsTrigger>
          <TabsTrigger value="select">Manual selection</TabsTrigger>
        </TabsList>

        <TabsContent value="all">
          <p className="text-sm text-muted-foreground mt-3">
            Include every instruction, fact and note in {projectLabel(project)}.
          </p>
        </TabsContent>

        <TabsContent value="search">
          <Input
            className="mt-3"
            placeholder="e.g. homelab networking setup"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </TabsContent>

        <TabsContent value="select">
          <div className="mt-3 space-y-2 max-h-80 overflow-y-auto">
            {!entitiesLoaded ? (
              <div className="space-y-2">
                {Array.from({ length: 5 }).map((_, i) => (
                  <div key={i} className="flex items-start gap-2 rounded-md border px-3 py-2">
                    <Skeleton className="mt-1 size-3.5 shrink-0 rounded-sm" />
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <Skeleton className="h-3 w-32" />
                      <Skeleton className="h-3 w-full max-w-64" />
                    </div>
                  </div>
                ))}
              </div>
            ) : entities.length === 0 ? (
              <p className="text-muted-foreground text-sm">Nothing filed in {projectLabel(project)} yet.</p>
            ) : (
              entities.map((entity) => (
                <label
                  key={entity.id}
                  className="flex items-start gap-2 px-3 py-2 rounded-md border cursor-pointer hover:bg-secondary/50"
                >
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={selected.has(entity.name)}
                    onChange={() => toggleSelected(entity.name)}
                  />
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-sm">{entity.name}</span>
                      <Badge variant="secondary">{entity.kind}</Badge>
                    </div>
                    <p className="text-muted-foreground text-xs mt-0.5">{entity.summary}</p>
                  </div>
                </label>
              ))
            )}
          </div>
        </TabsContent>
      </Tabs>

      <Button onClick={generate} disabled={!canGenerate || generating}>
        {generating ? "Generating…" : "Generate"}
      </Button>

      {output !== null && (
        <Card>
          <CardContent className="space-y-3">
            <Textarea readOnly value={output} className="min-h-64 font-mono text-xs" />
            <div className="flex items-center gap-3">
              <Button onClick={copy}>{copied ? "Copied!" : "Copy to clipboard"}</Button>
              <span className="text-muted-foreground text-xs">{output.length} characters</span>
            </div>
          </CardContent>
        </Card>
      )}
      </div>
    </Page>
  );
}
