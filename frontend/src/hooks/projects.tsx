import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api } from "../services/api";
import type { Project } from "../types";
import { useApi } from "./useApi";

interface ProjectsState {
  projects: Project[];
  current: Project | null;
  currentId: number | undefined;
  setCurrentId: (id: number) => void;
  reload: () => Promise<void>;
}

const Ctx = createContext<ProjectsState>({ projects: [], current: null, currentId: undefined, setCurrentId: () => {}, reload: async () => {} });

export function ProjectsProvider({ children }: { children: ReactNode }) {
  const { data, reload } = useApi(() => api.projects(), []);
  const [stored, setStored] = useState<number | undefined>(() => {
    const v = Number(localStorage.getItem("imageforge.project"));
    return Number.isFinite(v) && v > 0 ? v : undefined;
  });
  const projects = useMemo(() => data ?? [], [data]);
  const current = projects.find((p) => p.id === stored) ?? projects[0] ?? null;

  useEffect(() => {
    if (current) localStorage.setItem("imageforge.project", String(current.id));
  }, [current]);

  const setCurrentId = useCallback((id: number) => setStored(id), []);
  const value = useMemo(
    () => ({ projects, current, currentId: current?.id, setCurrentId, reload: async () => { await reload(); } }),
    [projects, current, setCurrentId, reload],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useProjects = () => useContext(Ctx);
