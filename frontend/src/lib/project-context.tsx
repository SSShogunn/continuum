import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { useApiClient } from "@/lib/api-client";

export const ALL_PROJECTS = "__all__";
export const GLOBAL = "";

export interface ProjectSummary {
  project: string;
  memories: number;
  remotes?: string[];
  paths?: string[];
}

interface ProjectContextValue {
  project: string;
  projects: ProjectSummary[];
  globalCount: number;
  setProject: (project: string) => void;
  refreshProjects: () => Promise<void>;
}

const ProjectContext = createContext<ProjectContextValue | null>(null);

const STORAGE_KEY = "continuum:project";

function readStoredProject(): string {
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? ALL_PROJECTS;
  } catch {
    return ALL_PROJECTS;
  }
}

export function projectLabel(project: string): string {
  if (project === ALL_PROJECTS) return "All projects";
  if (project === GLOBAL) return "Global";
  return project;
}

export function ProjectProvider({ children }: { children: React.ReactNode }) {
  const [project, setProjectState] = useState(readStoredProject);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [globalCount, setGlobalCount] = useState(0);
  const api = useApiClient();

  const refreshProjects = useCallback(async () => {
    const data = await api.get<{ global: number; projects: ProjectSummary[] }>("/api/memory/projects");
    setProjects(data.projects ?? []);
    setGlobalCount(data.global ?? 0);
  }, [api]);

  useEffect(() => {
    refreshProjects().catch(() => setProjects([]));
  }, [refreshProjects]);

  function setProject(next: string) {
    setProjectState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      return;
    }
  }

  return (
    <ProjectContext.Provider value={{ project, projects, globalCount, setProject, refreshProjects }}>
      {children}
    </ProjectContext.Provider>
  );
}

export function useProject() {
  const ctx = useContext(ProjectContext);
  if (!ctx) throw new Error("useProject must be used within a ProjectProvider");
  return ctx;
}
