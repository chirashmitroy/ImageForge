import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { AssetTile } from "../components/AssetTile";
import { Empty, ErrorBox, Loading, PageHead, ProgressBar, Spinner } from "../components/common";
import { Icon } from "../components/icons";
import { ImageViewer } from "../components/ImageViewer";
import { useProjects } from "../hooks/projects";
import { useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { clock } from "../services/format";
import type { Asset, UpscaleOptions, Video } from "../types";

const TARGETS = [
  { v: "", l: "Use the factor" },
  { v: "1920", l: "Full HD (1920 px long side)" },
  { v: "2560", l: "2K (2560 px)" },
  { v: "3840", l: "4K (3840 px)" },
  { v: "7680", l: "8K (7680 px) - images only" },
];

function Options({ kind, value, onChange, models }: { kind: "image" | "video"; value: UpscaleOptions; onChange: (v: UpscaleOptions) => void; models: { file: string }[] }) {
  const set = (p: Partial<UpscaleOptions>) => onChange({ ...value, ...p });
  const useTarget = Boolean(value.target);
  return (
    <div className="opt-grid">
      <div className="field">
        <label>Method</label>
        <select className="select" value={value.method} onChange={(e) => set({ method: e.target.value as UpscaleOptions["method"] })}>
          <option value="ai">AI (best quality, needs a model file)</option>
          <option value="classic">Classic (fast, no model)</option>
        </select>
      </div>
      {value.method === "ai" && (
        <div className="field">
          <label>AI model</label>
          <select className="select" value={value.model ?? ""} onChange={(e) => set({ model: e.target.value || null })}>
            <option value="">Automatic</option>
            {models.map((m) => <option key={m.file} value={m.file}>{m.file}</option>)}
          </select>
        </div>
      )}
      <div className="field">
        <label>Enlarge by</label>
        <select className="select" disabled={useTarget} value={value.scale ?? 2} onChange={(e) => set({ scale: Number(e.target.value) })}>
          {[1.5, 2, 3, 4, 6, 8].map((s) => <option key={s} value={s}>{s}x</option>)}
        </select>
      </div>
      <div className="field">
        <label>…or to a size</label>
        <select className="select" value={value.target ?? ""} onChange={(e) => set({ target: e.target.value ? Number(e.target.value) : null })}>
          {TARGETS.filter((t) => kind === "image" || t.v !== "7680").map((t) => <option key={t.v} value={t.v}>{t.l}</option>)}
        </select>
      </div>
      <div className="field">
        <label>Sharpen: {value.sharpen}%</label>
        <input type="range" min={0} max={200} step={10} value={value.sharpen} onChange={(e) => set({ sharpen: Number(e.target.value) })} />
      </div>
      {kind === "image" && (
        <div className="field">
          <label>Save as</label>
          <select className="select" value={value.format ?? "png"} onChange={(e) => set({ format: e.target.value as UpscaleOptions["format"] })}>
            <option value="png">PNG (lossless)</option><option value="jpg">JPG</option><option value="webp">WebP</option>
          </select>
        </div>
      )}
    </div>
  );
}

export default function Upscaler() {
  const toast = useToast();
  const { currentId } = useProjects();
  const [tab, setTab] = useState<"images" | "videos">("images");
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [opts, setOpts] = useState<UpscaleOptions>({ method: "ai", model: null, scale: 2, target: null, sharpen: 60, format: "png" });
  const [jobId, setJobId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  const status = useApi(() => api.upscaleStatus(), []);
  const assets = useApi(() => api.assets({ project_id: currentId, limit: 200, sort: "created", order: "desc" }), [currentId], { enabled: tab === "images" });
  const videos = useApi(() => api.videos({ project_id: currentId, sort: "created" }), [currentId], { enabled: tab === "videos" });
  const job = useApi(() => api.job(jobId!), [jobId], { enabled: jobId !== null });
  const newAssets = useApi(() => api.assets({ ids: job.data?.asset_ids ?? [], limit: 50 }), [(job.data?.asset_ids ?? []).join(",")], { enabled: (job.data?.asset_ids?.length ?? 0) > 0 });

  const models = status.data?.models ?? [];
  const noModel = opts.method === "ai" && status.data !== null && models.length === 0;
  const items = tab === "images" ? (assets.data?.items ?? []) : (videos.data ?? []).filter((v) => v.status === "ready");
  const running = job.data && (job.data.status === "queued" || job.data.status === "running");

  const toggle = (id: number) => setSel((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const switchTab = (t: "images" | "videos") => { setTab(t); setSel(new Set()); setJobId(null); if (t === "videos" && opts.target === 7680) setOpts({ ...opts, target: null }); };

  const start = async () => {
    setBusy(true);
    try {
      const ids = [...sel];
      const r = tab === "images" ? await api.upscaleImages(ids, opts, currentId) : await api.upscaleVideos(ids, opts, currentId);
      setJobId(r.job_id);
      toast("Upscaling started", "success");
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const first = useMemo(() => (tab === "images" ? (assets.data?.items ?? []).find((a) => sel.has(a.id)) : undefined), [tab, assets.data, sel]);
  const result = newAssets.data?.items?.[0];

  return (
    <>
      <PageHead title="Upscaler" sub="Increase the resolution of images and videos. Results are saved as new items; your originals are never changed." />
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="row" style={{ gap: 8, marginBottom: 12 }}>
          <button className={`btn ${tab === "images" ? "primary" : ""}`} onClick={() => switchTab("images")}>Images</button>
          <button className={`btn ${tab === "videos" ? "primary" : ""}`} onClick={() => switchTab("videos")}>Videos</button>
        </div>
        {status.data && (
          <div className="small muted" style={{ marginBottom: 10 }}>
            {models.length ? `AI models found: ${models.map((m) => m.file).join(", ")}` : "No AI upscaling model found. Put an ESRGAN .onnx file into the models folder (see README), or use the Classic method."}
            {status.data.problem ? ` ${status.data.problem}` : ""}
            {status.data.warning ? ` ${status.data.warning}` : ""}
          </div>
        )}
        <Options kind={tab === "images" ? "image" : "video"} value={opts} onChange={setOpts} models={models} />
        {tab === "videos" && opts.method === "ai" && <div className="small muted" style={{ marginTop: 8 }}>AI video upscaling processes every frame, so it is slow (a few frames per second on a GPU). Try a short clip first, or use Classic for quick results.</div>}
        <div className="row" style={{ marginTop: 14, gap: 10 }}>
          <button className="btn primary" disabled={busy || !sel.size || noModel || Boolean(running)} onClick={() => void start()}>
            <Icon name="wand" />Upscale {sel.size || ""} {tab === "images" ? (sel.size === 1 ? "image" : "images") : (sel.size === 1 ? "video" : "videos")}
          </button>
          {noModel && <span className="small muted">Choose Classic, or add a model file first.</span>}
        </div>
      </div>

      {job.data && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="card-head"><h2>{job.data.title}</h2><Link to="/jobs">Job Queue</Link></div>
          <ProgressBar value={job.data.progress} tone={job.data.status === "failed" ? "fail" : job.data.status === "completed" ? "done" : undefined} />
          <div className="small muted" style={{ marginTop: 6 }}>
            {running && <Spinner />} {job.data.current_item ?? job.data.status}
            {job.data.failed_items > 0 && ` · ${job.data.failed_items} failed`}
          </div>
          {job.data.error_message && <ErrorBox message={job.data.error_message} />}
          {Object.values((job.data as { result?: { failed?: Record<string, string> } }).result?.failed ?? {}).slice(0, 3).map((m, i) => <div key={i} className="small" style={{ color: "var(--red)" }}>{m}</div>)}
          {job.data.status !== "running" && job.data.status !== "queued" && (
            <div style={{ marginTop: 10 }}>
              {(job.data.video_ids?.length ?? 0) > 0 && <Link className="btn" to={`/videos?open=${job.data.video_ids[0]}`}>Open the upscaled video</Link>}
              {result && first && <ImageViewer before={first.original_url} after={result.original_url} mode="slider" />}
              {result && <div className="small muted" style={{ marginTop: 6 }}>Saved to your library as “{result.name}” ({result.width}×{result.height}). <Link to={`/remover?assets=${result.id}`}>Remove its background →</Link></div>}
            </div>
          )}
        </div>
      )}

      <section className="card">
        <div className="card-head"><h2>Choose {tab}</h2><span className="small muted">{sel.size} selected</span></div>
        {(tab === "images" ? assets : videos).loading ? <Loading /> :
          (tab === "images" ? assets : videos).error ? <ErrorBox message={(tab === "images" ? assets : videos).error!} /> :
          !items.length ? <Empty title={`No ${tab} yet`}>Add some from the Extractor, Library or Videos page first.</Empty> : (
            <div className="grid assets">
              {tab === "images"
                ? (items as Asset[]).map((a) => <AssetTile key={a.id} asset={a} selected={sel.has(a.id)} onToggle={() => toggle(a.id)} onOpen={() => toggle(a.id)} showProcessed={false} />)
                : (items as Video[]).map((v) => (
                  <div key={v.id} className={`tile ${sel.has(v.id) ? "selected" : ""}`} role="button" tabIndex={0} onClick={() => toggle(v.id)} onKeyDown={(e) => { if (e.key === "Enter") toggle(v.id); }}>
                    <label className="pick" onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.has(v.id)} onChange={() => toggle(v.id)} aria-label={`Select ${v.name}`} /></label>
                    <div className="thumb">{v.thumb_url ? <img src={v.thumb_url} alt={v.name} loading="lazy" /> : <Icon name="video" size={32} />}{v.duration ? <span className="vdur">{clock(v.duration)}</span> : null}</div>
                    <div className="meta"><div className="name ellipsis">{v.title || v.name}</div><div className="small muted">{v.width}×{v.height}</div></div>
                  </div>
                ))}
            </div>
          )}
      </section>
    </>
  );
}