import { Check, ChevronDown } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ALL_PROJECTS, GLOBAL, projectLabel, useProject } from "@/lib/project-context";

export function ProjectSwitcher() {
  const { project, projects, globalCount, setProject } = useProject();
  const options = [ALL_PROJECTS, GLOBAL, ...projects.map((p) => p.project)];
  const counts = new Map<string, number>([[GLOBAL, globalCount], ...projects.map((p) => [p.project, p.memories] as [string, number])]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger className="flex items-center gap-1.5 rounded-md border bg-secondary/40 px-3 py-1.5 text-sm font-medium hover:bg-secondary transition-colors">
        <span className="text-muted-foreground text-xs uppercase tracking-wide">Project</span>
        <span className="truncate max-w-28">{projectLabel(project)}</span>
        <ChevronDown className="size-3.5 text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        {options.map((p, i) => (
          <div key={p || "global"}>
            {i === 2 && <DropdownMenuSeparator />}
            <DropdownMenuItem onClick={() => setProject(p)} className="justify-between gap-2">
              <span className="truncate">{projectLabel(p)}</span>
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                {counts.has(p) && counts.get(p)}
                {p === project && <Check className="size-3.5 text-foreground" />}
              </span>
            </DropdownMenuItem>
          </div>
        ))}
        {projects.length === 0 && (
          <p className="px-2 py-1.5 text-xs text-muted-foreground">
            Projects appear once the plugin runs inside a git repo.
          </p>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
