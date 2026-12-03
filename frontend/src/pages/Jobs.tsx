import { useState } from "react";
import { Link } from "react-router-dom";
import { Empty, ErrorBox, JobBadge, Loading, PageHead, ProgressBar } from "../components/common";
import { Icon } from "../components/icons";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { dateTime, host, plural, timeAgo } from "../services/format";
import type { Job } from "../types";

const FILTERS: [string, string][] = [["", "All"], ["running,queued", "Active"], ["completed", "Completed"], ["failed", "Failed"], ["cancelled", "Cancelled"]];

export default function Jobs() {
  const toast = useToast();
  const confirm = useConfirm();
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const { data, error, loading, reload } = useApi(() => api.jobs(filter || undefined), [filter]);

  const act = async (fn: () => Promise<unknown>, okMsg?: string) => {
    try { await fn(); if (okMsg) toast(okMsg, "success"); void reload(); } catch (e) { toast(e instanceof Error ? e.message : "Action failed", "error"); }
  };
  const cancel = async (j: Job) => {
    if (await confirm({ title: "Cancel this job?", message: "Items already finished are kept. Cancellation takes effect between items.", confirmLabel: "Cancel job", danger: true })) await act(() => api.cancelJob(j.id));
  };
  const clear = async () => {
    if (await confirm({ title: "Clear completed job history?", message: "Only finished jobs are removed. Your images are not touched.", confirmLabel: "Clear history", danger: true })) {
      await act(async () => { const r = await api.clearJobs(false); toast(`Removed ${plural(r.deleted, "job")}`, "success"); });
    }
  };
  const folder = (j: Job) => act(() => api.openFolder(j.output_dir ?? "data"));

  return (
    <div className="page">
      <PageHead title="Job Queue" sub="Everything that runs in the background: scans, downloads, video downloads and background removal.">
        <button className="btn" onClick={() => void clear()}><Icon name="trash" />Clear completed history</button>
      </PageHead>
      <div className="toolbar">
        <div className="seg">{FILTERS.map(([k, label]) => <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>{label}</button>)}</div>
      </div>
      {loading && !data && <Loading />}
      {error && <ErrorBox message={error} onRetry={() => void reload()} />}
      {data && data.length === 0 && <Empty title="No jobs here">Jobs appear when you scan pages, download images or remove backgrounds.</Empty>}
      <div className="stack">
        {(data ?? []).map((j) => {
          const tone = j.status === "failed" ? "fail" : j.status === "completed" ? (j.failed_items > 0 ? "warn" : "done") : undefined;
          const failedEntries = Object.entries(j.failed);
          return (
            <div key={j.id} className="card">
              <div className="row between gap wrap">
                <div className="row gap wrap">
                  <strong>{j.title}</strong><JobBadge job={j} />
                  <span className="small faint">#{j.id} · {j.job_type.replace("_", " ")} · {timeAgo(j.completed_at ?? j.started_at ?? j.created_at)}</span>
                </div>
                <div className="row gap-sm wrap">
                  {j.can_cancel && <button className="btn sm danger" onClick={() => void cancel(j)}><Icon name="stop" size={14} />Cancel</button>}
                  {j.can_retry && <button className="btn sm" onClick={() => void act(() => api.retryJob(j.id), "Job queued again")}><Icon name="retry" size={14} />Retry{j.failed_items ? " failed" : ""}</button>}
                  {j.job_type === "scan" && <Link className="btn sm" to={`/extractor?job=${j.id}`}>View results</Link>}
                  {j.video_ids?.length > 0 && <Link className="btn sm" to={`/videos?open=${j.video_ids[0]}`}>Open video{j.video_ids.length > 1 ? "s" : ""}</Link>}
                  {j.job_type !== "scan" && j.asset_ids.length > 0 && <Link className="btn sm" to={`/remover?assets=${j.asset_ids.join(",")}`}>Open images</Link>}
                  {j.output_dir && j.status !== "queued" && <button className="btn sm ghost" onClick={() => void folder(j)}><Icon name="open" size={14} />Output folder</button>}
                  <button className="btn sm ghost" onClick={() => setOpen(open === j.id ? null : j.id)}>{open === j.id ? "Hide" : "Details"}</button>
                </div>
              </div>
              <div style={{ margin: "10px 0 6px" }}><ProgressBar value={j.progress} tone={tone} /></div>
              <div className="small muted ellipsis">
                {j.status === "running" ? j.current_item ?? "Working..." : j.error_message ?? `${j.done_items} of ${j.total_items} done`}
                {j.total_items > 0 && j.status === "running" && ` · ${j.done_items + j.failed_items}/${j.total_items} · ${Math.max(0, j.total_items - j.done_items - j.failed_items)} remaining`}
              </div>
              {open === j.id && (
                <div className="stack" style={{ marginTop: 12 }}>
                  <dl className="kv">
                    <dt>Created</dt><dd>{dateTime(j.created_at)}</dd>
                    <dt>Started</dt><dd>{dateTime(j.started_at)}</dd>
                    <dt>Finished</dt><dd>{dateTime(j.completed_at)}</dd>
                    <dt>Items</dt><dd>{j.done_items} succeeded · {j.failed_items} failed · {j.total_items} total</dd>
                  </dl>
                  {failedEntries.length > 0 && (
                    <div className="alert error">
                      <strong>Errors</strong>
                      <ul className="why">{failedEntries.map(([k, msg]) => <li key={k}><span className="mono">{k.startsWith("http") ? host(k) : `item ${k}`}</span>: {msg}</li>)}</ul>
                    </div>
                  )}
                  {j.error_message && failedEntries.length === 0 && j.status === "failed" && <div className="alert error">{j.error_message}</div>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
