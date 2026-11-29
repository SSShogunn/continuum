import { useState } from "react";
import { Check, Monitor, Moon, Sun, Settings as SettingsIcon } from "lucide-react";
import { useTheme } from "@/lib/theme-context";
import { ALL_PROJECTS, GLOBAL, projectLabel, useProject } from "@/lib/project-context";
import { useApiClient } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Page } from "@/components/page";
import { DeleteAccountCard, ProfileTab } from "@/components/account-profile";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

const THEME_OPTIONS = [
  { value: "light" as const, label: "Light", icon: Sun },
  { value: "dark" as const, label: "Dark", icon: Moon },
  { value: "system" as const, label: "System", icon: Monitor },
];

function PreferencesTab() {
  const { theme, setTheme } = useTheme();
  const { projects, globalCount } = useProject();

  return (
    <div className="grid gap-4 mt-4 sm:grid-cols-2">
      <Card>
        <CardContent className="space-y-3">
          <h3 className="text-sm font-medium">Theme</h3>
          <div className="flex gap-2">
            {THEME_OPTIONS.map(({ value, label, icon: Icon }) => (
              <Button
                key={value}
                variant={theme === value ? "default" : "outline"}
                onClick={() => setTheme(value)}
                className="gap-1.5"
              >
                <Icon className="size-3.5" />
                {label}
                {theme === value && <Check className="size-3.5" />}
              </Button>
            ))}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-3">
          <h3 className="text-sm font-medium">Projects</h3>
          <p className="text-muted-foreground text-xs">
            Created automatically from the git repo you work in with the plugin. Global memories ({globalCount})
            apply in every project.
          </p>
          {projects.length === 0 ? (
            <p className="text-muted-foreground text-xs">No projects yet.</p>
          ) : (
            <ul className="space-y-2">
              {projects.map((p) => (
                <li key={p.project} className="text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-medium">{p.project}</span>
                    <span className="text-muted-foreground">{p.memories} memories</span>
                  </div>
                  {[...(p.remotes ?? []), ...(p.paths ?? [])].map((where) => (
                    <p key={where} className="truncate font-mono text-[11px] text-muted-foreground">
                      {where}
                    </p>
                  ))}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function DangerZoneTab() {
  const api = useApiClient();
  const { project, setProject, refreshProjects } = useProject();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const deletable = project !== ALL_PROJECTS && project !== GLOBAL;

  async function deleteProject() {
    setDeleting(true);
    setError(null);
    try {
      await api.post("/api/memory/delete-project", { project });
      setConfirmOpen(false);
      setConfirmText("");
      setProject(ALL_PROJECTS);
      await refreshProjects();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div className="space-y-6 mt-4">
      <Card className="border-destructive/40">
        <CardContent className="space-y-3">
          <h3 className="text-sm font-medium">Delete project</h3>
          <p className="text-muted-foreground text-xs">
            Permanently deletes every memory entry and knowledge-graph fact in the project selected
            in the sidebar. Global memories are never touched. This cannot be undone.
          </p>
          <Button variant="destructive" disabled={!deletable} onClick={() => setConfirmOpen(true)}>
            {deletable ? <>Delete &quot;{project}&quot;</> : `Select a project to delete (now: ${projectLabel(project)})`}
          </Button>
        </CardContent>
      </Card>

      <DeleteAccountCard />

      <Dialog open={confirmOpen} onOpenChange={(open) => { setConfirmOpen(open); if (!open) setConfirmText(""); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete project?</DialogTitle>
            <DialogDescription>
              Type <span className="font-mono text-foreground">{project}</span> to confirm. This
              permanently deletes all memories and graph data in this project.
            </DialogDescription>
          </DialogHeader>
          <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={project} />
          {error && <p className="text-destructive text-xs font-mono">{error}</p>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmOpen(false)}>Cancel</Button>
            <Button
              variant="destructive"
              disabled={confirmText !== project || deleting}
              onClick={deleteProject}
            >
              {deleting ? "Deleting…" : "Delete project"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function SettingsPage() {
  const [tab, setTab] = useState("profile");

  return (
    <Page
      title="Settings"
      description="Profile and preferences"
      icon={SettingsIcon}
      width="content"
    >

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="profile">Profile</TabsTrigger>
          <TabsTrigger value="preferences">Preferences</TabsTrigger>
          <TabsTrigger value="danger">Danger Zone</TabsTrigger>
        </TabsList>

        <TabsContent value="profile">
          <ProfileTab />
        </TabsContent>

        <TabsContent value="preferences">
          <PreferencesTab />
        </TabsContent>

        <TabsContent value="danger">
          <DangerZoneTab />
        </TabsContent>
      </Tabs>
    </Page>
  );
}
