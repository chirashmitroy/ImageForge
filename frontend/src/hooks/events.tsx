import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { Job } from "../types";

interface EventsState {
  /** Bumped (throttled) whenever the backend reports changed data. Use it to refetch. */
  version: number;
  jobs: Record<number, Job>;
  connected: boolean;
}

const Ctx = createContext<EventsState>({ version: 0, jobs: {}, connected: false });

export function EventsProvider({ children }: { children: ReactNode }) {
  const [version, setVersion] = useState(0);
  const [jobs, setJobs] = useState<Record<number, Job>>({});
  const [connected, setConnected] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  const bump = useCallback(() => {
    if (timer.current !== undefined) return;
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      setVersion((v) => v + 1);
    }, 300);
  }, []);

  useEffect(() => {
    const es = new EventSource("/api/events");
    es.onopen = () => { setConnected(true); bump(); };
    es.onerror = () => setConnected(false);
    es.onmessage = (m) => {
      try {
        const ev = JSON.parse(m.data) as { type: string; job?: Job };
        if (ev.type === "job" && ev.job) {
          const job = ev.job;
          setJobs((prev) => ({ ...prev, [job.id]: job }));
        }
        bump();
      } catch { /* ignore malformed event */ }
    };
    return () => es.close();
  }, [bump]);

  const value = useMemo(() => ({ version, jobs, connected }), [version, jobs, connected]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useEvents = () => useContext(Ctx);

/** Live view of one job: the latest event wins over the fetched copy. */
export function useLiveJob(id: number | null | undefined, fallback?: Job | null): Job | null {
  const { jobs } = useEvents();
  return (id ? jobs[id] : undefined) ?? fallback ?? null;
}
