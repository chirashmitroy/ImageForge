import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";

/* ---------------------------------------------------------------- toasts */
type ToastKind = "info" | "success" | "error";
interface ToastItem { id: number; kind: ToastKind; text: string }
const ToastCtx = createContext<(text: string, kind?: ToastKind) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

/* ---------------------------------------------------------------- confirm */
interface ConfirmOptions { title: string; message?: string; confirmLabel?: string; danger?: boolean }
type ConfirmFn = (o: ConfirmOptions) => Promise<boolean>;
const ConfirmCtx = createContext<ConfirmFn>(async () => false);
export const useConfirm = () => useContext(ConfirmCtx);

export function UiProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const next = useRef(1);
  const [confirmState, setConfirmState] = useState<(ConfirmOptions & { resolve: (v: boolean) => void }) | null>(null);

  const toast = useCallback((text: string, kind: ToastKind = "info") => {
    const id = next.current++;
    setToasts((t) => [...t, { id, kind, text }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 8000 : 4000);
  }, []);

  const confirm = useCallback<ConfirmFn>((o) => new Promise((resolve) => setConfirmState({ ...o, resolve })), []);
  const close = (v: boolean) => { confirmState?.resolve(v); setConfirmState(null); };

  useEffect(() => {
    if (!confirmState) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [confirmState]);

  return (
    <ToastCtx.Provider value={toast}>
      <ConfirmCtx.Provider value={confirm}>
        {children}
        <div className="toasts" role="status" aria-live="polite">
          {toasts.map((t) => (
            <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>
          ))}
        </div>
        {confirmState && (
          <div className="modal-backdrop" onMouseDown={() => close(false)}>
            <div className="modal small" role="alertdialog" aria-modal="true" onMouseDown={(e) => e.stopPropagation()}>
              <h3>{confirmState.title}</h3>
              {confirmState.message && <p className="muted">{confirmState.message}</p>}
              <div className="row end gap">
                <button className="btn ghost" onClick={() => close(false)}>Cancel</button>
                <button className={`btn ${confirmState.danger ? "danger" : "primary"}`} autoFocus onClick={() => close(true)}>
                  {confirmState.confirmLabel ?? "Confirm"}
                </button>
              </div>
            </div>
          </div>
        )}
      </ConfirmCtx.Provider>
    </ToastCtx.Provider>
  );
}
