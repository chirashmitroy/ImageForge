import { DependencyList, useCallback, useEffect, useRef, useState } from "react";
import { useEvents } from "./events";

interface Options {
  /** Refetch whenever the backend announces changes (default true). */
  live?: boolean;
  enabled?: boolean;
}

export function useApi<T>(fn: () => Promise<T>, deps: DependencyList, opts: Options = {}) {
  const { live = true, enabled = true } = opts;
  const { version } = useEvents();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(enabled);
  const seq = useRef(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;

  const reload = useCallback(async () => {
    const my = ++seq.current;
    try {
      const d = await fnRef.current();
      if (my === seq.current) { setData(d); setError(null); }
    } catch (e) {
      if (my === seq.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, []);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (enabled) { setLoading(true); void reload(); } }, [...deps, enabled]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (live && enabled && version > 0) void reload(); }, [version]);

  return { data, error, loading, reload, setData };
}
