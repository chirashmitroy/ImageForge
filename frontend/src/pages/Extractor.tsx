import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Drawer, Empty, ErrorBox, JobBadge, Loading, Modal, PageHead, ProgressBar, ProjectSelect } from "../components/common";
import { Icon } from "../components/icons";
import { ImageViewer } from "../components/ImageViewer";
import { useLiveJob } from "../hooks/events";
import { useProjects } from "../hooks/projects";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { bytes, dims, host, megapixels, plural } from "../services/format";
import type { Candidate, Scan, UrlValidation } from "../types";

const LAST_KEY = "imageforge.lastScan";

export default function Extractor() {
  const nav = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const [params, setParams] = useSearchParams();
  const { current, currentId, setCurrentId } = useProjects();
  const fileRef = useRef<HTMLInputElement>(null);

  const jobId = Number(params.get("job")) || null;
  const projectParam = Number(params.get("project")) || null;

  const [text, setText] = useState("");
  const [validation, setValidation] = useState<UrlValidation | null>(null);
  const [mode, setMode] = useState<"select" | "quick">("select");
  const [removeBg, setRemoveBg] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [dlJobId, setDlJobId] = useState<number | null>(null);
  const [showDup, setShowDup] = useState(false);
  const [showSmall, setShowSmall] = useState(false);
  const [showFailed, setShowFailed] = useState(false);
  const [detail, setDetail] = useState<Candidate | null>(null);
  const [compare, setCompare] = useState<Candidate[]>([]);
  const [compareOpen, setCompareOpen] = useState(false);

  const { data: settings } = useApi(() => api.settings(), [], { live: false });
  const minDim = Number(settings?.values["extraction.min_dimension"] ?? 200);
  const defaultsApplied = useRef(false);
  useEffect(() => {
    if (settings && !defaultsApplied.current) {
      defaultsApplied.current = true;
      setMode(settings.values["general.default_mode"] === "quick" ? "quick" : "select");
      setRemoveBg(Boolean(settings.values["general.auto_remove_bg"]));
    }
  }, [settings]);

  useEffect(() => { if (projectParam) setCurrentId(projectParam); }, [projectParam, setCurrentId]);
  useEffect(() => {
    if (!jobId) {
      const last = Number(localStorage.getItem(LAST_KEY));
      if (last) setParams({ job: String(last) }, { replace: true });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // URL validation (debounced) before anything is scanned.
  useEffect(() => {
    if (!text.trim()) { setValidation(null); return; }
    const t = window.setTimeout(() => { api.validateUrls(text).then(setValidation).catch(() => setValidation(null)); }, 350);
    return () => window.clearTimeout(t);
  }, [text]);

  const results = useApi(() => api.scanResults(jobId!), [jobId], { enabled: Boolean(jobId) });
  const job = useLiveJob(jobId, results.data?.job);
  const dlFetched = useApi(() => api.job(dlJobId!), [dlJobId], { enabled: dlJobId !== null });
  const dlJob = useLiveJob(dlJobId, dlJobId !== null ? dlFetched.data : null);

  useEffect(() => {
    if (results.error && /not found/i.test(results.error)) { localStorage.removeItem(LAST_KEY); setParams({}, { replace: true }); }
  }, [results.error, setParams]);

  const start = async () => {
    if (!validation?.valid.length) return;
    setSubmitting(true);
    try {
      const r = await api.scan(validation.valid, { project_id: currentId, mode, remove_background: removeBg });
      localStorage.setItem(LAST_KEY, String(r.job_id));
      setParams({ job: String(r.job_id) });
      setDlJobId(null);
      setCompare([]);
      setText("");
      if (r.duplicates.length) toast(`${plural(r.duplicates.length, "duplicate URL")} ignored`, "info");
    } catch (e) {
      toast(e instanceof Error ? e.message : "Could not start the scan", "error");
    } finally {
      setSubmitting(false);
    }
  };

  const importFile = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > 2_000_000) { toast("That file is too large for a URL list", "error"); return; }
    const content = await f.text();
    setText((t) => (t.trim() ? t.trimEnd() + "\n" : "") + content);
    toast(`Loaded ${f.name}`, "success");
  };

  const select = useCallback(async (c: Candidate) => {
    if (c.status === "failed") return;
    results.setData((prev) => prev && ({
      ...prev,
      scans: prev.scans.map((s) => (s.candidates.some((x) => x.id === c.id)
        ? { ...s, candidates: s.candidates.map((x) => ({ ...x, selected: x.id === c.id })) } : s)),
    }));
    try { await api.selectCandidate(c.id, true); } catch (e) {
      toast(e instanceof Error ? e.message : "Could not select", "error");
      void results.reload();
    }
  }, [results, toast]);

  const scans = results.data?.scans ?? [];
  const selectedList = useMemo(() => scans.flatMap((s) => s.candidates.filter((c) => c.selected && c.status !== "failed")), [scans]);
  const pending = selectedList.filter((c) => !c.asset_id);

  const download = async (removeAfter: boolean) => {
    if (!pending.length) { toast("Everything selected is already downloaded", "info"); return; }
    try {
      const r = await api.downloadCandidates({ candidate_ids: pending.map((c) => c.id), project_id: currentId, remove_background: removeAfter });
      setDlJobId(r.job_id);
    } catch (e) { toast(e instanceof Error ? e.message : "Download failed", "error"); }
  };

  const retry = async (id: number) => {
    try { await api.retryJob(id); void results.reload(); } catch (e) { toast(e instanceof Error ? e.message : "Retry failed", "error"); }
  };
  const cancel = async (id: number) => {
    if (await confirm({ title: "Cancel this job?", message: "Work already finished is kept.", confirmLabel: "Cancel job", danger: true })) {
      try { await api.cancelJob(id); } catch (e) { toast(e instanceof Error ? e.message : "Could not cancel", "error"); }
    }
  };

  const toggleCompare = (c: Candidate) => setCompare((prev) => (prev.some((x) => x.id === c.id) ? prev.filter((x) => x.id !== c.id) : [...prev.slice(-1), c]));

  const quickAssets = job?.status === "completed" && mode === "quick" ? job.asset_ids : [];
  const dlAssets = dlJob?.status === "completed" ? dlJob.asset_ids : [];

  return (
    <div className="page">
      <PageHead title="Image Extractor" sub="Find the highest-resolution image on any page, preview it, and download the original.">
        <button className="btn" onClick={() => fileRef.current?.click()}><Icon name="upload" />Import URLs from file</button>
        <input ref={fileRef} type="file" accept=".txt,.csv,.list,text/plain" hidden onChange={(e) => { void importFile(e.target.files?.[0]); e.target.value = ""; }} />
      </PageHead>

      <div className="stack">
        <section className="card">
          <div className="row gap wrap" style={{ alignItems: "flex-start" }}>
            <div className="grow" style={{ minWidth: 320 }}>
              <textarea className="input" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false}
                placeholder={"Paste one or more page URLs (one per line)\nhttps://example.com/product/123\nhttps://www.pinterest.com/pin/456/"} aria-label="Page URLs" />
              <div className="small" style={{ marginTop: 6 }}>
                {validation ? (
                  <>
                    <span className={validation.valid.length ? "" : "muted"}>{plural(validation.valid.length, "URL")} ready</span>
                    {validation.duplicates.length > 0 && <span className="muted"> · {plural(validation.duplicates.length, "duplicate")} will be skipped</span>}
                    {validation.invalid.length > 0 && <span style={{ color: "var(--red)" }}> · Invalid: {validation.invalid.slice(0, 3).map((i) => i.input).join(", ")}{validation.invalid.length > 3 ? "..." : ""}</span>}
                  </>
                ) : <span className="muted">Scanning uses the internet. Everything after download stays on this computer.</span>}
              </div>
            </div>
            <div className="col gap" style={{ minWidth: 260 }}>
              <div className="field"><label>Save to project</label><ProjectSelect value={currentId} onChange={setCurrentId} /></div>
              <div className="field">
                <label>Mode</label>
                <div className="seg" role="tablist">
                  <button className={mode === "select" ? "on" : ""} onClick={() => setMode("select")} title="Review candidates and pick one per page">Selection</button>
                  <button className={mode === "quick" ? "on" : ""} onClick={() => setMode("quick")} title="Automatically download the best candidate">Quick</button>
                </div>
              </div>
              {mode === "quick" && (
                <label className="check"><input type="checkbox" checked={removeBg} onChange={(e) => setRemoveBg(e.target.checked)} />Remove background automatically</label>
              )}
              <button className="btn primary" disabled={!validation?.valid.length || submitting} onClick={() => void start()}>
                {submitting ? <span className="spinner" /> : <Icon name="extract" />}
                {mode === "quick" ? "Quick extract" : "Scan pages"}
              </button>
            </div>
          </div>
        </section>

        {jobId && results.loading && !results.data && <Loading label="Loading scan..." />}
        {jobId && results.error && !results.data && <ErrorBox message={results.error} onRetry={() => void results.reload()} />}

        {job && (
          <section className="card">
            <div className="row between gap wrap">
              <div className="row gap"><strong>{job.title}</strong><JobBadge job={job} /></div>
              <div className="row gap">
                {job.can_cancel && <button className="btn sm danger" onClick={() => void cancel(job.id)}><Icon name="stop" size={14} />Cancel</button>}
                {job.can_retry && <button className="btn sm" onClick={() => void retry(job.id)}><Icon name="retry" size={14} />Retry {job.failed_items ? "failed pages" : ""}</button>}
                <button className="btn sm ghost" onClick={() => { localStorage.removeItem(LAST_KEY); setParams({}); }}>Clear</button>
              </div>
            </div>
            {(job.status === "running" || job.status === "queued") && (
              <div className="stack" style={{ marginTop: 10 }}>
                <ProgressBar value={job.progress} />
                <div className="small muted ellipsis">{job.current_item ?? "Waiting to start..."} · {job.done_items + job.failed_items} of {job.total_items} pages</div>
              </div>
            )}
            {job.status === "failed" && <div className="alert error" style={{ marginTop: 10 }}>{job.error_message}</div>}
            {job.status === "completed" && job.failed_items > 0 && (
              <div className="alert warn" style={{ marginTop: 10 }}>
                <strong>{plural(job.failed_items, "page")} could not be processed:</strong>
                <ul className="why">{Object.entries(job.failed).map(([url, msg]) => <li key={url}><span className="mono">{host(url)}</span>: {msg}</li>)}</ul>
              </div>
            )}
          </section>
        )}

        {quickAssets.length > 0 && (
          <div className="alert info row between gap wrap">
            <span>Quick extract saved {plural(quickAssets.length, "image")} to {current?.name}.</span>
            <span className="row gap">
              <button className="btn sm blue" onClick={() => nav(`/remover?assets=${quickAssets.join(",")}`)}><Icon name="wand" size={14} />Open in Background Remover</button>
              <Link className="btn sm" to="/library">Asset Library</Link>
            </span>
          </div>
        )}

        {scans.length > 0 && (
          <div className="toolbar">
            <label className="check"><input type="checkbox" checked={showSmall} onChange={(e) => setShowSmall(e.target.checked)} />Show small images</label>
            <label className="check"><input type="checkbox" checked={showDup} onChange={(e) => setShowDup(e.target.checked)} />Show duplicates</label>
            <label className="check"><input type="checkbox" checked={showFailed} onChange={(e) => setShowFailed(e.target.checked)} />Show inaccessible</label>
            <span className="right" />
            <button className="btn" disabled={compare.length < 2} onClick={() => setCompareOpen(true)}><Icon name="compare" />Compare ({compare.length}/2)</button>
          </div>
        )}

        {scans.map((s) => (
          <ScanSection key={s.id} scan={s} minDim={minDim} showDup={showDup} showSmall={showSmall} showFailed={showFailed}
            compare={compare} onSelect={select} onDetail={setDetail} onCompare={toggleCompare} />
        ))}

        {!jobId && scans.length === 0 && (
          <Empty title="Paste a page URL to begin">
            ImageForge reads the page, tests every candidate image for its real size, ranks them, and lets you choose.
            It never bypasses logins or anti-bot protection, so some sites will only expose thumbnails.
          </Empty>
        )}
      </div>

      {(selectedList.length > 0 || dlJob) && (
        <div className="actionbar">
          {dlJob && dlJob.status !== "completed" && dlJob.status !== "failed" ? (
            <div className="row gap" style={{ minWidth: 320 }}>
              <span className="spinner" /><div className="grow"><div className="small">{dlJob.title}</div><ProgressBar value={dlJob.progress} /></div>
            </div>
          ) : dlJob ? (
            <>
              {dlJob.status === "failed" || dlJob.failed_items > 0
                ? <span style={{ color: "var(--red)" }}>{dlJob.error_message}</span>
                : <span><Icon name="check" size={16} /> Saved {plural(dlAssets.length, "image")} to {current?.name}</span>}
              {dlJob.can_retry && <button className="btn sm" onClick={() => void retry(dlJob.id)}><Icon name="retry" size={14} />Retry</button>}
              {dlAssets.length > 0 && <button className="btn blue" onClick={() => nav(`/remover?assets=${dlAssets.join(",")}`)}><Icon name="wand" />Remove backgrounds</button>}
              <button className="btn ghost" onClick={() => setDlJobId(null)}>Dismiss</button>
            </>
          ) : (
            <>
              <span><strong>{plural(selectedList.length, "page")}</strong> selected{pending.length < selectedList.length ? ` · ${selectedList.length - pending.length} already downloaded` : ""}</span>
              <button className="btn" disabled={!pending.length} onClick={() => void download(false)}><Icon name="download" />Download originals</button>
              <button className="btn primary" disabled={!pending.length} onClick={() => void download(true)}><Icon name="wand" />Download &amp; remove background</button>
            </>
          )}
        </div>
      )}

      {detail && <CandidateDrawer candidate={detail} onClose={() => setDetail(null)} onUse={(c) => { void select(c); setDetail(null); }} />}
      {compareOpen && compare.length === 2 && (
        <Modal title="Compare candidates" onClose={() => setCompareOpen(false)}>
          <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            {compare.map((c) => (
              <div key={c.id} className="stack">
                <ImageViewer before={c.full_url} mode="before" height="48vh" />
                <div className="kv">
                  <dt>Size</dt><dd><strong>{dims(c.width, c.height)}</strong> {megapixels(c.width, c.height)}</dd>
                  <dt>File</dt><dd>{(c.file_format ?? "?").toUpperCase()} · {bytes(c.file_size)}</dd>
                  <dt>Found via</dt><dd>{c.method}</dd>
                  <dt>Score</dt><dd>{c.score.toFixed(1)}</dd>
                </div>
                <button className="btn primary" onClick={() => { void select(c); setCompareOpen(false); }}>Use this one</button>
              </div>
            ))}
          </div>
        </Modal>
      )}
    </div>
  );
}

interface SectionProps {
  scan: Scan; minDim: number; showDup: boolean; showSmall: boolean; showFailed: boolean; compare: Candidate[];
  onSelect: (c: Candidate) => void; onDetail: (c: Candidate) => void; onCompare: (c: Candidate) => void;
}

function ScanSection({ scan, minDim, showDup, showSmall, showFailed, compare, onSelect, onDetail, onCompare }: SectionProps) {
  const isSmall = (c: Candidate) => Math.min(c.width ?? 0, c.height ?? 0) < minDim;
  const visible = scan.candidates.filter((c) =>
    (c.selected || c.asset_id) ? true
      : c.status === "failed" ? showFailed
      : c.dup_of ? showDup
      : isSmall(c) ? showSmall : true);
  const hidden = scan.candidates.length - visible.length;
  const running = scan.status === "pending" || scan.status === "running";
  return (
    <section className="card">
      <div className="card-head">
        <div className="grow" style={{ minWidth: 0 }}>
          <h2 className="ellipsis">{scan.page_title || host(scan.page_url)}</h2>
          <div className="small muted ellipsis"><a href={scan.final_url ?? scan.page_url} target="_blank" rel="noreferrer noopener">{scan.page_url}</a></div>
        </div>
        <div className="row gap-sm wrap">
          {scan.adapters.filter((a) => a !== "generic").map((a) => <span key={a} className="badge blue">{a}</span>)}
          {running && <span className="badge blue"><span className="spinner" />Scanning</span>}
          {scan.status === "failed" && <span className="badge red">Failed</span>}
          {scan.status === "done" && <span className="badge">{plural(scan.candidates.length, "candidate")}</span>}
        </div>
      </div>
      {scan.status === "failed" && <div className="alert error" style={{ marginBottom: 12 }}>{scan.error_message}</div>}
      {visible.length > 0 ? (
        <div className="grid cands">
          {visible.map((c) => (
            <CandidateCard key={c.id} c={c} dimmed={isSmall(c) || Boolean(c.dup_of) || c.status === "failed"} inCompare={compare.some((x) => x.id === c.id)}
              onSelect={onSelect} onDetail={onDetail} onCompare={onCompare} />
          ))}
        </div>
      ) : scan.status === "done" && <div className="muted">No candidates to show with the current filters.</div>}
      {hidden > 0 && <div className="small muted" style={{ marginTop: 10 }}>{plural(hidden, "candidate")} hidden (small, duplicate or inaccessible). Use the filters above to show them.</div>}
    </section>
  );
}

function CandidateCard({ c, dimmed, inCompare, onSelect, onDetail, onCompare }: {
  c: Candidate; dimmed: boolean; inCompare: boolean;
  onSelect: (c: Candidate) => void; onDetail: (c: Candidate) => void; onCompare: (c: Candidate) => void;
}) {
  const failed = c.status === "failed";
  return (
    <div className={`tile ${c.selected ? "selected" : ""} ${dimmed && !c.selected ? "dim" : ""}`}>
      {!failed && <input className="cand-radio" type="radio" checked={c.selected} onChange={() => onSelect(c)} aria-label="Use this candidate" />}
      <div className="corner">
        {c.rank === 1 && !failed && <span className="badge yellow">Best match</span>}
        {c.source_type === "upgrade" && !failed && <span className="badge blue">Larger variant</span>}
        {c.dup_of && <span className="badge">Duplicate</span>}
        {c.asset_id && <span className="badge green">Downloaded</span>}
      </div>
      <div className="thumb checker" onClick={() => (failed ? onDetail(c) : onSelect(c))}>
        {failed ? <div className="col" style={{ height: "100%", justifyContent: "center", padding: 14, textAlign: "center" }} ><span className="small" style={{ color: "var(--red)" }}>{c.error_message}</span></div>
          : <img src={c.preview_url} alt="Candidate" loading="lazy" />}
      </div>
      <div className="meta">
        <div className="row between">
          <span className="cand-dims">{dims(c.width, c.height)}</span>
          {!failed && <span className="small muted score" title="Ranking score">{c.score.toFixed(0)} pts</span>}
        </div>
        <div className="small muted">{failed ? host(c.image_url) : `${(c.file_format ?? "?").toUpperCase()} · ${bytes(c.file_size)} · ${megapixels(c.width, c.height)}`}</div>
        <div className="row between" style={{ marginTop: 6 }}>
          <button className="btn sm ghost" onClick={() => onDetail(c)}>Details</button>
          {!failed && <label className="check small"><input type="checkbox" checked={inCompare} onChange={() => onCompare(c)} />Compare</label>}
        </div>
      </div>
    </div>
  );
}

function CandidateDrawer({ candidate: c, onClose, onUse }: { candidate: Candidate; onClose: () => void; onUse: (c: Candidate) => void }) {
  return (
    <Drawer title="Candidate details" onClose={onClose}>
      {c.status !== "failed" && <ImageViewer before={c.full_url} mode="before" height="44vh" />}
      {c.status === "failed" && <div className="alert error">{c.error_message}</div>}
      <dl className="kv">
        <dt>Dimensions</dt><dd><strong>{dims(c.width, c.height)}</strong> {megapixels(c.width, c.height)}</dd>
        <dt>File</dt><dd>{(c.file_format ?? "?").toUpperCase()} · {bytes(c.file_size)}</dd>
        <dt>Found via</dt><dd>{c.method} <span className="faint">({c.source_type})</span></dd>
        <dt>Score</dt><dd>{c.score.toFixed(1)} (rank {c.rank})</dd>
        <dt>Image URL</dt><dd><a href={c.image_url} target="_blank" rel="noreferrer noopener" className="mono" style={{ wordBreak: "break-all" }}>{c.image_url}</a></dd>
        {c.upgraded_from && <><dt>Derived from</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{c.upgraded_from}</dd></>}
      </dl>
      <div>
        <h3>Why it was ranked this way</h3>
        <ul className="why">{c.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
      </div>
      {c.status !== "failed" && <button className="btn primary" onClick={() => onUse(c)}>Use this image</button>}
    </Drawer>
  );
}
