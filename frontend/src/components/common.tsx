import { ReactNode, useEffect } from "react";
import type { Job, ProcessingStatus } from "../types";
import { useProjects } from "../hooks/projects";
import { Icon } from "./icons";

export function Spinner() {
  return <span className="spinner" role="progressbar" aria-label="Loading" />;
}

export function Loading({ label = "Loading..." }: { label?: string }) {
  return <div className="row gap muted" style={{ padding: 30, justifyContent: "center" }}><Spinner />{label}</div>;
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="alert error row between gap">
      <span>{message}</span>
      {onRetry && <button className="btn sm" onClick={onRetry}><Icon name="retry" size={14} />Retry</button>}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      <div className="pagehead-actions">{children}</div>
    </div>
  );
}

export function ProgressBar({ value, tone }: { value: number; tone?: "done" | "fail" | "warn" }) {
  return (
    <div className={`progress ${tone ?? ""}`} role="progressbar" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${Math.round(Math.min(1, Math.max(0, value)) * 100)}%` }} />
    </div>
  );
}

export function JobBadge({ job }: { job: Pick<Job, "status" | "failed_items" | "cancel_requested"> }) {
  if (job.status === "running") return <span className="badge blue"><Spinner />{job.cancel_requested ? "Cancelling" : "Running"}</span>;
  if (job.status === "queued") return <span className="badge">Queued</span>;
  if (job.status === "completed") {
    return job.failed_items > 0
      ? <span className="badge amber">Completed with {job.failed_items} error{job.failed_items > 1 ? "s" : ""}</span>
      : <span className="badge green">Completed</span>;
  }
  if (job.status === "failed") return <span className="badge red">Failed</span>;
  return <span className="badge">Cancelled</span>;
}

export function ProcessingBadge({ status }: { status: ProcessingStatus }) {
  switch (status) {
    case "done": return <span className="badge green">Transparent</span>;
    case "processing": return <span className="badge blue"><Spinner />Processing</span>;
    case "queued": return <span className="badge">Queued</span>;
    case "failed": return <span className="badge red">Failed</span>;
    default: return <span className="badge">Original only</span>;
  }
}

export function Drawer({ title, onClose, children, actions }: { title: ReactNode; onClose: () => void; children: ReactNode; actions?: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true">
        <div className="drawer-head">
          <h2 className="grow ellipsis">{title}</h2>
          {actions}
          <button className="btn ghost icon" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  );
}

export function Modal({ title, onClose, children, size }: { title: ReactNode; onClose: () => void; children: ReactNode; size?: "small" | "medium" }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className={`modal ${size ?? ""}`} role="dialog" aria-modal="true" onMouseDown={(e) => e.stopPropagation()}>
        <div className="row between">
          <h2>{title}</h2>
          <button className="btn ghost icon" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function ProjectSelect({ value, onChange, className }: { value?: number; onChange: (id: number) => void; className?: string }) {
  const { projects } = useProjects();
  return (
    <select className={`select ${className ?? ""}`} value={value ?? ""} onChange={(e) => onChange(Number(e.target.value))} aria-label="Project">
      {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  );
}
