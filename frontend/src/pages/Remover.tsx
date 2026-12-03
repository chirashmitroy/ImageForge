import { DragEvent, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { AssetTile } from "../components/AssetTile";
import { Empty, ErrorBox, Loading, Modal, PageHead, ProcessingBadge, ProgressBar } from "../components/common";
import { Icon } from "../components/icons";
import { ImageViewer, ViewMode } from "../components/ImageViewer";
import { useProjects } from "../hooks/projects";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { bytes, dims, duration, plural } from "../services/format";
import type { Asset } from "../types";

export default function Remover() {
  const toast = useToast();
  const confirm = useConfirm();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { currentId } = useProjects();
  const fileRef = useRef<HTMLInputElement>(null);

  const ids = useMemo(() => (params.get("assets") ?? "").split(",").map(Number).filter((n) => n > 0), [params]);
  const idsKey = ids.join(",");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [mode, setMode] = useState<ViewMode>("slider");
  const [over, setOver] = useState(false);
  const [picker, setPicker] = useState(false);
  const [busy, setBusy] = useState(false);

  const assetsQ = useApi(() => api.assets({ ids, limit: 500 }), [idsKey], { enabled: ids.length > 0 });
  const model = useApi(() => api.modelStatus(), []);
  const activeJobs = useApi(() => api.jobs("running,queued"), []);

  const items = useMemo(() => {
    const byId = new Map((assetsQ.data?.items ?? []).map((a) => [a.id, a]));
    return ids.map((i) => byId.get(i)).filter((a): a is Asset => Boolean(a));
  }, [assetsQ.data, ids]);
  const selected = items.find((a) => a.id === selectedId) ?? items[0] ?? null;
  const bgJob = (activeJobs.data ?? []).find((j) => j.job_type === "background_removal");

  const setIds = (next: number[]) => setParams(next.length ? { assets: next.join(",") } : {}, { replace: true });
  const addIds = (add: number[]) => setIds([...new Set([...ids, ...add])]);

  const upload = async (files: File[]) => {
    const vids = files.filter((f) => f.type.startsWith("video/") || /\.(mp4|m4v|mov|webm|mkv|avi|flv|wmv|mpe?g|ogv|3gp|ts)$/i.test(f.name));
    if (vids.length) {                      // videos have their own page: add them there and open the first one
      let first: number | null = null;
      for (const f of vids) {
        try { const v = await api.importVideo(f, currentId); first ??= v.id; } catch (e) { toast(`${f.name}: ${e instanceof Error ? e.message : "failed"}`, "error"); }
      }
      if (first !== null) { toast("Videos are handled on the Videos page. Opening it...", "info"); nav(`/videos?open=${first}`); return; }
    }
    files = files.filter((f) => !vids.includes(f));
    if (!files.length) return;
    const imgs = files.filter((f) => f.type.startsWith("image/") || /\.(jpe?g|png|webp|gif|bmp|tiff?|avif)$/i.test(f.name));
    if (!imgs.length) { toast("Drop image files (JPG, PNG, WebP...) or a video", "error"); return; }
    try {
      const r = await api.importFiles(imgs, currentId);
      r.errors.forEach((e) => toast(`${e.name}: ${e.message}`, "error"));
      if (r.duplicates) toast(`${plural(r.duplicates, "image")} already in this project; reusing the existing copy`, "info");
      if (r.assets.length) { addIds(r.assets.map((a) => a.id)); setSelectedId(r.assets[0].id); }
    } catch (e) { toast(e instanceof Error ? e.message : "Import failed", "error"); }
  };

  const onDrop = (e: DragEvent) => { e.preventDefault(); setOver(false); void upload(Array.from(e.dataTransfer.files)); };

  const run = async (list: Asset[]) => {
    if (!list.length) return;
    setBusy(true);
    try {
      await api.removeBackground(list.map((a) => a.id), list[0].project_id);
      toast(`Queued ${plural(list.length, "image")} for background removal`, "success");
      void assetsQ.reload(); void activeJobs.reload();
    } catch (e) { toast(e instanceof Error ? e.message : "Could not start processing", "error"); } finally { setBusy(false); }
  };

  const reprocess = async (a: Asset) => {
    if (a.has_processed && !(await confirm({ title: "Reprocess this image?", message: "The current transparent PNG will be replaced. The original is never changed.", confirmLabel: "Reprocess" }))) return;
    await run([a]);
  };

  const loadModel = async () => {
    try { await api.loadModel(); toast("Model loaded", "success"); } catch (e) { toast(e instanceof Error ? e.message : "Could not load the model", "error"); }
    void model.reload();
  };

  const pending = items.filter((a) => a.processing_status === "none" || a.processing_status === "failed");
  const failed = items.filter((a) => a.processing_status === "failed");
  const processed = items.filter((a) => a.has_processed);
  const m = model.data;

  return (
    <div className="page">
      <PageHead title="Background Remover" sub="Local AI cut-outs with before/after preview. Nothing is uploaded anywhere.">
        <button className="btn" onClick={() => setPicker(true)}><Icon name="library" />Add from library</button>
        <button className="btn" onClick={() => fileRef.current?.click()}><Icon name="upload" />Upload images</button>
        <input ref={fileRef} type="file" accept="image/*,video/*,.mkv,.mov" multiple hidden onChange={(e) => { void upload(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
      </PageHead>

      {bgJob && (
        <div className="alert info" style={{ marginBottom: 14 }}>
          <div className="row between gap"><span><span className="spinner" /> {bgJob.title}: {bgJob.current_item ?? "starting"}</span><span className="small">{bgJob.done_items + bgJob.failed_items}/{bgJob.total_items}</span></div>
          <div style={{ marginTop: 8 }}><ProgressBar value={bgJob.progress} /></div>
        </div>
      )}

      <div className="split">
        {/* --------------------------------------------------------- left: workspace list */}
        <div className="stack">
          <div className={`drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
            onDrop={onDrop} onClick={() => fileRef.current?.click()} role="button" tabIndex={0}>
            <Icon name="upload" size={22} />
            <div style={{ fontWeight: 600, marginTop: 4 }}>Drop images (or videos) here</div>
            <div className="small">or click to browse · JPG, PNG, WebP, GIF</div>
          </div>
          {assetsQ.loading && ids.length > 0 && !assetsQ.data && <Loading />}
          {assetsQ.error && <ErrorBox message={assetsQ.error} onRetry={() => void assetsQ.reload()} />}
          <div className="card flush" style={{ padding: 6 }}>
            {items.length === 0 ? <div className="muted small" style={{ padding: 14 }}>No images yet. Drop files, add from your library, or send images from the Image Extractor.</div>
              : items.map((a) => (
                <div key={a.id} className={`workitem ${selected?.id === a.id ? "active" : ""}`} onClick={() => setSelectedId(a.id)}>
                  <div className={`list-thumb ${a.processed_thumb_url ? "checker" : ""}`}><img src={a.processed_thumb_url ?? a.thumb_url} alt="" loading="lazy" /></div>
                  <div className="grow" style={{ minWidth: 0 }}>
                    <div className="ellipsis" style={{ fontWeight: 600 }}>{a.name}</div>
                    <div className="small muted">{dims(a.width, a.height)}</div>
                    <ProcessingBadge status={a.processing_status} />
                  </div>
                  <button className="btn ghost icon" title="Remove from workspace (the asset is kept)" onClick={(e) => { e.stopPropagation(); setIds(ids.filter((i) => i !== a.id)); }}><Icon name="x" size={14} /></button>
                </div>
              ))}
          </div>
        </div>

        {/* --------------------------------------------------------- center: viewer */}
        <div className="stack" style={{ minWidth: 0 }}>
          {selected ? (
            <>
              <div className="row between wrap gap">
                <div className="seg" role="tablist" aria-label="View mode">
                  {([["slider", "Slider"], ["side", "Side by side"], ["after", "Transparent"], ["before", "Original"]] as [ViewMode, string][]).map(([k, label]) => (
                    <button key={k} className={mode === k ? "on" : ""} onClick={() => setMode(k)} disabled={k !== "before" && !selected.processed_url}>{label}</button>
                  ))}
                </div>
                <span className="small muted">Scroll to zoom · drag to pan · double-click to reset</span>
              </div>
              <ImageViewer before={selected.original_url} after={selected.processed_url} mode={selected.processed_url ? mode : "before"} />
              {selected.processing_status === "failed" && <div className="alert error"><strong>Processing failed:</strong> {selected.error_message}</div>}
              {selected.processing_status === "done" && selected.error_message && <div className="alert warn">{selected.error_message}</div>}
            </>
          ) : <Empty title="Choose an image to start">Upload or select images on the left. Results appear here with a before/after slider.</Empty>}
        </div>

        {/* --------------------------------------------------------- right: controls */}
        <div className="stack">
          <section className="card">
            <h2 style={{ marginBottom: 8 }}>Model</h2>
            {!m ? <Loading /> : (
              <div className="stack small">
                <div className="row gap-sm"><span className={`dot ${m.loaded ? "on" : ""}`} />{m.loaded ? <span>{m.model} · <strong>{m.provider === "CUDAExecutionProvider" ? "GPU (CUDA)" : "CPU"}</strong></span> : <span className="muted">Not loaded (loads on first use)</span>}</div>
                {m.warning && <div className="alert warn">{m.warning}</div>}
                {m.problem && <div className="alert error">{m.problem}</div>}
                {!m.loaded && !m.model_file && !m.problem && <div className="alert warn">No BRIA model file found. Put <code>bria-rmbg-2.0.onnx</code> in the models folder, or pick another engine in Settings.</div>}
                <div className="muted">Providers available: {m.available_providers.length ? m.available_providers.map((p) => p.replace("ExecutionProvider", "")).join(", ") : "none (install onnxruntime)"}</div>
                <div className="row gap">
                  {!m.loaded && <button className="btn sm" onClick={() => void loadModel()}>Load now</button>}
                  <Link to="/settings" className="btn sm ghost">Model settings</Link>
                </div>
              </div>
            )}
          </section>

          <section className="card stack">
            <h2>Process</h2>
            <button className="btn primary" disabled={!selected || busy || selected.processing_status === "queued" || selected.processing_status === "processing"}
              onClick={() => selected && void reprocess(selected)}>
              <Icon name="wand" />{selected?.has_processed ? "Reprocess this image" : "Remove background"}
            </button>
            <button className="btn" disabled={busy || pending.length === 0} onClick={() => void run(pending)}>Process all pending ({pending.length})</button>
            {failed.length > 0 && <button className="btn danger" disabled={busy} onClick={() => void run(failed)}><Icon name="retry" size={15} />Retry failed ({failed.length})</button>}
          </section>

          <section className="card stack">
            <h2>Export</h2>
            {selected?.has_processed
              ? <a className="btn" href={`/api/assets/${selected.id}/processed?download=1`}><Icon name="download" />Download transparent PNG</a>
              : <button className="btn" disabled><Icon name="download" />Download transparent PNG</button>}
            <button className="btn" disabled={processed.length === 0}
              onClick={() => api.exportAssets(processed.map((a) => a.id), "processed").catch((e) => toast(e.message, "error"))}>
              Export all as ZIP ({processed.length})
            </button>
          </section>

          {selected && (
            <section className="card">
              <h2 style={{ marginBottom: 8 }}>Details</h2>
              <dl className="kv">
                <dt>Size</dt><dd>{dims(selected.width, selected.height)}</dd>
                <dt>Original</dt><dd>{(selected.file_format ?? "").toUpperCase()} · {bytes(selected.file_size)}</dd>
                {selected.has_processed && <><dt>Processed in</dt><dd>{duration(selected.processing_ms)}</dd><dt>Model</dt><dd>{selected.model_name}</dd><dt>Ran on</dt><dd>{selected.provider?.replace("ExecutionProvider", "")}</dd></>}
              </dl>
            </section>
          )}
        </div>
      </div>

      {picker && <LibraryPicker exclude={ids} onClose={() => setPicker(false)} onAdd={(added) => { addIds(added); setPicker(false); }} />}
    </div>
  );
}

function LibraryPicker({ exclude, onClose, onAdd }: { exclude: number[]; onClose: () => void; onAdd: (ids: number[]) => void }) {
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const { data, loading, error } = useApi(() => api.assets({ q, limit: 120 }), [q], { live: false });
  const items = (data?.items ?? []).filter((a) => !exclude.includes(a.id));
  return (
    <Modal title="Add images from your library" onClose={onClose}>
      <input className="input" placeholder="Search by name or source..." value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
      {loading && !data && <Loading />}
      {error && <ErrorBox message={error} />}
      {data && items.length === 0 && <Empty title="Nothing to add">Every matching image is already in the workspace.</Empty>}
      <div className="grid assets" style={{ maxHeight: "52vh", overflow: "auto" }}>
        {items.map((a) => (
          <AssetTile key={a.id} asset={a} selected={picked.has(a.id)} showProcessed={false}
            onToggle={() => setPicked((p) => { const n = new Set(p); if (n.has(a.id)) n.delete(a.id); else n.add(a.id); return n; })}
            onOpen={() => setPicked((p) => { const n = new Set(p); if (n.has(a.id)) n.delete(a.id); else n.add(a.id); return n; })} />
        ))}
      </div>
      <div className="row end gap">
        <button className="btn ghost" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={picked.size === 0} onClick={() => onAdd([...picked])}>Add {picked.size || ""} to workspace</button>
      </div>
    </Modal>
  );
}
