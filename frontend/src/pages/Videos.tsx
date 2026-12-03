import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Drawer, Empty, ErrorBox, Loading, PageHead, ProgressBar, ProjectSelect, Spinner } from "../components/common";
import { Icon } from "../components/icons";
import { useProjects } from "../hooks/projects";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { bytes, clock, host, plural, timeAgo } from "../services/format";
import type { Video, VideoBgOptions, VideoCaps, VideoFormat, VideoItem, VideoProbe } from "../types";

const FORMAT_LABEL: Record<VideoFormat, string> = {
  webm_alpha: "Transparent WebM (plays in browsers and most editors)",
  mov_alpha: "Transparent ProRes 4444 .mov (video editors, large files)",
  mp4_color: "MP4 on a solid color (green screen, white, any color)",
  mp4_matte: "Black & white mask video (luma matte for editors)",
};
const QUALITIES: [string, string][] = [["best", "Best available"], ["2160", "Up to 4K"], ["1440", "Up to 1440p"], ["1080", "Up to 1080p"], ["720", "Up to 720p"], ["480", "Up to 480p"], ["360", "Up to 360p"]];
const DEFAULT_BG: VideoBgOptions = { format: "webm_alpha", color: "#00ff00", smooth: 35, max_side: 1920, fps_cap: 0 };

/* ------------------------------------------------------------------ shared pieces */
function BgOptionsForm({ value, onChange, caps }: { value: VideoBgOptions; onChange: (v: VideoBgOptions) => void; caps: VideoCaps | null }) {
  const set = (patch: Partial<VideoBgOptions>) => onChange({ ...value, ...patch });
  return (
    <div className="opt-grid">
      <div className="field" style={{ gridColumn: "1 / -1" }}>
        <label>Output</label>
        <select className="select" value={value.format} onChange={(e) => set({ format: e.target.value as VideoFormat })}>
          {(Object.keys(FORMAT_LABEL) as VideoFormat[]).map((f) => (
            <option key={f} value={f} disabled={caps ? !caps.formats[f] : false}>{FORMAT_LABEL[f]}</option>
          ))}
        </select>
      </div>
      {value.format === "mp4_color" && (
        <div className="field"><label>Background color</label><input type="color" value={value.color ?? "#00ff00"} onChange={(e) => set({ color: e.target.value })} /></div>
      )}
      <div className="field">
        <label>Edge smoothing over time: {value.smooth ?? 0}%</label>
        <input type="range" min={0} max={80} step={5} value={value.smooth ?? 0} onChange={(e) => set({ smooth: Number(e.target.value) })} />
        <div className="help">Reduces flicker. Lower it for very fast motion.</div>
      </div>
      <div className="field">
        <label>Largest side</label>
        <select className="select" value={value.max_side ?? 0} onChange={(e) => set({ max_side: Number(e.target.value) })}>
          <option value={0}>Original size</option><option value={3840}>3840 px (4K)</option><option value={1920}>1920 px (Full HD)</option>
          <option value={1280}>1280 px (HD)</option><option value={854}>854 px (fast)</option>
        </select>
      </div>
      <div className="field">
        <label>Frame rate</label>
        <select className="select" value={value.fps_cap ?? 0} onChange={(e) => set({ fps_cap: Number(e.target.value) })}>
          <option value={0}>Keep original</option><option value={60}>Max 60 fps</option><option value={30}>Max 30 fps (faster)</option><option value={24}>Max 24 fps</option>
        </select>
      </div>
    </div>
  );
}

function VideoBadge({ v }: { v: Video }) {
  if (v.status === "downloading" && v.origin === "upscale") return <span className="badge blue"><Spinner />Upscaling {Math.round(v.processing_progress * 100)}%</span>;
  if (v.status === "downloading" || v.status === "queued") return <span className="badge blue"><Spinner />Downloading</span>;
  if (v.status === "failed") return <span className="badge red">Failed</span>;
  switch (v.processing_status) {
    case "done": return <span className="badge green">Background removed</span>;
    case "processing": return <span className="badge blue"><Spinner />{Math.round(v.processing_progress * 100)}%</span>;
    case "queued": return <span className="badge">Queued</span>;
    case "failed": return <span className="badge red">Processing failed</span>;
    default: return <span className="badge">Original</span>;
  }
}

function SyncedPlayers({ before, after, alpha, poster }: { before: string; after: string; alpha: boolean; poster?: string }) {
  const a = useRef<HTMLVideoElement>(null);
  const b = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const va = a.current, vb = b.current;
    if (!va || !vb) return;
    const sync = (force = false) => { if (force || Math.abs(vb.currentTime - va.currentTime) > 0.25) vb.currentTime = va.currentTime; };
    const play = () => { sync(true); void vb.play().catch(() => {}); };
    const pause = () => { vb.pause(); sync(true); };
    const rate = () => { vb.playbackRate = va.playbackRate; };
    const seek = () => sync(true);
    const tick = () => sync();
    va.addEventListener("play", play); va.addEventListener("pause", pause); va.addEventListener("seeking", seek);
    va.addEventListener("timeupdate", tick); va.addEventListener("ratechange", rate);
    return () => {
      va.removeEventListener("play", play); va.removeEventListener("pause", pause); va.removeEventListener("seeking", seek);
      va.removeEventListener("timeupdate", tick); va.removeEventListener("ratechange", rate);
    };
  }, [before, after]);
  return (
    <div className="sbs">
      <div><div className="tagline">Original (use these controls)</div><div className="player"><video ref={a} src={before} poster={poster} controls playsInline preload="metadata" loop /></div></div>
      <div><div className="tagline">Result</div><div className={`player ${alpha ? "checker" : ""}`}><video ref={b} src={after} muted playsInline preload="metadata" loop /></div></div>
    </div>
  );
}

/* ------------------------------------------------------------------ detail drawer */
type ViewMode = "original" | "result" | "side";

function VideoDrawer({ id, caps, onClose }: { id: number; caps: VideoCaps | null; onClose: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { current } = useProjects();
  const { data: v, error, reload } = useApi(() => api.video(id), [id]);
  const { data: settings } = useApi(() => api.settings(), [], { live: false });
  const [mode, setMode] = useState<ViewMode | null>(null);
  const [opts, setOpts] = useState<VideoBgOptions>(DEFAULT_BG);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!settings) return;
    const s = settings.values;
    setOpts({ format: s["video.bg_format"] as VideoFormat, color: String(s["video.bg_color"]), smooth: Number(s["video.bg_smooth"]),
              max_side: Number(s["video.bg_max_side"]), fps_cap: Number(s["video.bg_fps_cap"]) });
  }, [settings]);

  if (!v) return <Drawer title="Video" onClose={onClose}>{error ? <ErrorBox message={error} onRetry={() => void reload()} /> : <Loading />}</Drawer>;

  const done = v.processing_status === "done" && v.processed_url;
  const resultAlpha = v.processed_format === "webm_alpha" || v.processed_format === "mov_alpha";
  const browserCantPlay = v.processed_format === "mov_alpha";
  const view: ViewMode = mode ?? (done ? "result" : "original");
  const working = v.processing_status === "queued" || v.processing_status === "processing";

  const run = async () => {
    setBusy(true);
    try {
      await api.removeVideoBackground([v.id], opts, v.project_id);
      toast("Background removal started. Follow it in the Job Queue.", "success");
      void reload();
    } catch (e) { toast(e instanceof Error ? e.message : "Could not start", "error"); } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!(await confirm({ title: "Delete this video?", message: "The original and any processed result are removed from disk.", confirmLabel: "Delete", danger: true }))) return;
    try { await api.deleteVideos([v.id]); toast("Video deleted", "success"); onClose(); } catch (e) { toast(e instanceof Error ? e.message : "Delete failed", "error"); }
  };

  return (
    <Drawer title={v.title || v.name} onClose={onClose}>
      <div className="stack">
        {v.status !== "ready" ? (
          <div className={`alert ${v.status === "failed" ? "error" : "info"}`}>{v.status === "failed" ? v.error_message ?? "The download failed." : "This video is still downloading. Progress is shown in the Job Queue."}</div>
        ) : (
          <>
            <div className="seg">
              <button className={view === "original" ? "on" : ""} onClick={() => setMode("original")}>Original</button>
              <button className={view === "result" ? "on" : ""} disabled={!done} onClick={() => setMode("result")}>Result</button>
              <button className={view === "side" ? "on" : ""} disabled={!done || browserCantPlay} onClick={() => setMode("side")}>Side by side</button>
            </div>
            {view === "original" && v.original_url && <div className="player"><video key={v.original_url} src={v.original_url} poster={v.thumb_url ?? undefined} controls playsInline preload="metadata" loop /></div>}
            {view === "result" && done && (browserCantPlay
              ? <div className="player checker"><div className="player-note">ProRes 4444 files are made for editors (Premiere, DaVinci Resolve, After Effects) and can’t be previewed in a browser. Download it below, or process again as WebM to preview here.</div></div>
              : <div className={`player ${resultAlpha ? "checker" : ""}`}><video key={v.processed_url!} src={v.processed_url!} controls playsInline preload="metadata" loop /></div>)}
            {view === "side" && done && v.original_url && <SyncedPlayers before={v.original_url} after={v.processed_url!} alpha={resultAlpha} poster={v.thumb_url ?? undefined} />}
          </>
        )}

        {v.processing_status === "failed" && <div className="alert error"><strong>Processing failed:</strong> {v.error_message}</div>}
        {working && <div><ProgressBar value={v.processing_progress} /><div className="small muted" style={{ marginTop: 4 }}>{v.processing_status === "queued" ? "Waiting for the GPU..." : `${Math.round(v.processing_progress * 100)}% processed`}</div></div>}

        {v.status === "ready" && (
          <section className="card stack">
            <h2>{done ? "Process again" : "Remove background"}</h2>
            <BgOptionsForm value={opts} onChange={setOpts} caps={caps} />
            <button className="btn primary" disabled={busy || working} onClick={() => void run()}><Icon name="wand" />{done ? "Reprocess with these options" : "Remove background"}</button>
            <div className="small muted">Runs on your own GPU, frame by frame. A 10-second 1080p clip usually takes under a minute on an RTX-class card.</div>
          </section>
        )}

        <section className="card">
          <h2 style={{ marginBottom: 8 }}>Details</h2>
          <dl className="kv">
            <dt>Size</dt><dd>{v.width && v.height ? `${v.width} × ${v.height}` : "-"}{v.fps ? ` · ${Math.round(v.fps * 100) / 100} fps` : ""}</dd>
            <dt>Length</dt><dd>{clock(v.duration) || "-"}{v.has_audio ? " · with audio" : " · no audio"}</dd>
            <dt>Original</dt><dd>{(v.file_format ?? "").toUpperCase()} · {bytes(v.file_size)}</dd>
            {done && <><dt>Result</dt><dd>{v.processed_format?.replace("_", " ")} · {bytes(v.processed_size)}</dd><dt>Ran on</dt><dd>{v.provider?.replace("ExecutionProvider", "")} · {v.processing_ms ? `${(v.processing_ms / 1000).toFixed(1)} s` : ""}</dd></>}
            {v.source_page_url && <><dt>Source</dt><dd className="ellipsis"><a href={v.source_page_url} target="_blank" rel="noreferrer noopener">{host(v.source_page_url)}</a></dd></>}
            <dt>Added</dt><dd>{timeAgo(v.created_at)}</dd>
          </dl>
        </section>

        <div className="row gap wrap">
          {v.original_url && <a className="btn" href={`${v.original_url}?download=1`}><Icon name="download" />Original</a>}
          {done && <a className="btn" href={`/api/videos/${v.id}/processed?download=1`}><Icon name="download" />Result</a>}
          <button className="btn danger" onClick={() => void remove()}><Icon name="trash" />Delete</button>
          {current && current.id !== v.project_id && <span className="small faint">Stored in another project</span>}
        </div>
      </div>
    </Drawer>
  );
}

/* ------------------------------------------------------------------ finder */
interface Result { url: string; status: "loading" | "done" | "error"; probe?: VideoProbe; error?: string }

function ItemCard({ item, on, onToggle, quality }: { item: VideoItem; on: boolean; onToggle: () => void; quality: string }) {
  const [imgOk, setImgOk] = useState(true);
  const blocked = item.audio_only || item.live;
  const q = quality === "best" ? 99999 : Number(quality);
  const pick = item.heights.length ? (item.heights.find((h) => h <= q) ?? item.heights[item.heights.length - 1]) : item.height;
  return (
    <div className={`vitem ${on ? "on" : ""}`} onClick={() => !blocked && onToggle()} role="button" tabIndex={0}
      onKeyDown={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); if (!blocked) onToggle(); } }}>
      <input type="checkbox" checked={on} disabled={blocked} onChange={onToggle} onClick={(e) => e.stopPropagation()} aria-label={`Select ${item.title}`} />
      <div className="vthumb">
        {item.thumbnail && imgOk ? <img src={`/api/videos/thumb-proxy?url=${encodeURIComponent(item.thumbnail)}`} alt="" loading="lazy" onError={() => setImgOk(false)} /> : <Icon name="video" size={28} />}
        {item.duration ? <span className="vdur">{clock(item.duration)}</span> : null}
      </div>
      <div className="vinfo stack" style={{ minWidth: 0 }}>
        <strong className="ellipsis" title={item.title}>{item.title}</strong>
        <div className="small muted row gap-sm wrap">
          {item.extractor && <span className="badge">{item.extractor}</span>}
          {pick ? <span>{pick}p{item.heights.length > 1 ? ` of ${item.heights[0]}p max` : ""}</span> : <span>size unknown</span>}
          {item.filesize ? <span>~{bytes(item.filesize)}</span> : null}
          {item.kind === "hls" || item.kind === "dash" ? <span>stream</span> : null}
        </div>
        {item.uploader && <div className="small faint ellipsis">{item.uploader}</div>}
        {blocked && <div className="small" style={{ color: "var(--amber)" }}>{item.live ? "Live streams can’t be downloaded." : "Audio only."}</div>}
      </div>
    </div>
  );
}

function Finder({ caps, settingsDefaults }: { caps: VideoCaps | null; settingsDefaults: { quality: string; bg: VideoBgOptions } }) {
  const toast = useToast();
  const { currentId, projects } = useProjects();
  const [project, setProject] = useState<number | undefined>(undefined);
  const [text, setText] = useState("");
  const [deep, setDeep] = useState(false);
  const [quality, setQuality] = useState(settingsDefaults.quality);
  const [removeBg, setRemoveBg] = useState(false);
  const [bg, setBg] = useState<VideoBgOptions>(settingsDefaults.bg);
  const [results, setResults] = useState<Result[]>([]);
  const [picked, setPicked] = useState<Record<string, VideoItem>>({});
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  useEffect(() => setQuality(settingsDefaults.quality), [settingsDefaults.quality]);
  useEffect(() => setBg(settingsDefaults.bg), [settingsDefaults.bg]);
  const target = project ?? currentId ?? projects[0]?.id;

  const scan = async () => {
    const urls = [...new Set(text.split(/[\s,]+/).map((u) => u.trim()).filter(Boolean))].slice(0, 20);
    if (urls.length === 0) { toast("Paste at least one link first", "error"); return; }
    setBusy(true);
    setPicked({});
    setResults(urls.map((url) => ({ url, status: "loading" })));
    let next = 0;
    const worker = async () => {
      while (next < urls.length) {
        const i = next++;
        const url = urls[i];
        try {
          const probe = await api.probeVideo(url, deep);
          setResults((r) => r.map((x, k) => (k === i ? { ...x, status: "done", probe } : x)));
          if (probe.items.length === 1 && !probe.items[0].audio_only && !probe.items[0].live) {
            setPicked((p) => ({ ...p, [`${url}#${probe.items[0].id}`]: probe.items[0] }));
          }
        } catch (e) {
          setResults((r) => r.map((x, k) => (k === i ? { ...x, status: "error", error: e instanceof Error ? e.message : "Failed" } : x)));
        }
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    setBusy(false);
  };

  const toggle = (key: string, item: VideoItem) =>
    setPicked((p) => { const n = { ...p }; if (n[key]) delete n[key]; else n[key] = item; return n; });

  const selected = Object.values(picked);
  const start = async () => {
    setStarting(true);
    try {
      await api.downloadVideos({ items: selected, project_id: target, quality, remove_background: removeBg, bg_options: removeBg ? bg : undefined });
      toast(`Downloading ${plural(selected.length, "video")}. Progress is shown below and in the Job Queue.`, "success");
      setPicked({});
    } catch (e) { toast(e instanceof Error ? e.message : "Could not start the download", "error"); } finally { setStarting(false); }
  };

  return (
    <section className="card stack">
      <div className="card-head"><h2>Find videos</h2><span className="small muted">YouTube, X, TikTok, Vimeo, Reddit, news sites, direct files, streams and ~1,800 more</span></div>
      <textarea className="input" rows={3} placeholder={"Paste one or more page links, one per line\nhttps://example.com/some-page-with-a-video"} value={text} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void scan(); }} aria-label="Video page links" />
      <div className="row gap wrap">
        <label className="check" title="Opens the page in a hidden browser and records the media it plays. Needs Playwright (see README)."><input type="checkbox" checked={deep} onChange={(e) => setDeep(e.target.checked)} />Deep scan (use a real browser)</label>
        <select className="select" style={{ width: "auto" }} value={quality} onChange={(e) => setQuality(e.target.value)} aria-label="Download quality">{QUALITIES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        <label className="check"><input type="checkbox" checked={removeBg} onChange={(e) => setRemoveBg(e.target.checked)} />Remove background after download</label>
        <span className="grow" />
        <ProjectSelect value={target} onChange={setProject} />
        <button className="btn primary" disabled={busy || !text.trim()} onClick={() => void scan()}>{busy ? <Spinner /> : <Icon name="extract" />}Find videos</button>
      </div>
      {removeBg && <div className="card" style={{ background: "var(--surface-2)" }}><BgOptionsForm value={bg} onChange={setBg} caps={caps} /></div>}

      {results.length > 0 && (
        <div className="stack">
          {results.map((r) => (
            <div key={r.url} className="stack">
              <div className="row gap-sm wrap small">
                <Icon name="link" size={14} /><strong className="ellipsis" style={{ maxWidth: 520 }} title={r.url}>{host(r.url) || r.url}</strong>
                {r.status === "loading" && <span className="muted row gap-sm"><Spinner />Looking for videos...</span>}
                {r.probe && <span className="badge">{r.probe.method === "yt-dlp" ? "Video site" : r.probe.method === "page" ? "Found in page" : "Found by browser"}</span>}
                {r.probe && <span className="muted">{plural(r.probe.items.length, "video")}</span>}
              </div>
              {r.status === "error" && <div className="alert error small">{r.error}</div>}
              {r.probe?.notes.map((n) => <div key={n} className="alert warn small">{n}</div>)}
              {r.probe?.items.map((it) => {
                const key = `${r.url}#${it.id}`;
                return <ItemCard key={key} item={it} on={Boolean(picked[key])} onToggle={() => toggle(key, it)} quality={quality} />;
              })}
            </div>
          ))}
          {!busy && results.every((r) => r.status === "error") && !deep && (
            <div className="small muted">Nothing found? Tick <strong>Deep scan</strong> for pages whose player only loads the video with JavaScript. Videos protected by DRM (Netflix, Disney+, Prime Video) can’t be downloaded by design.</div>
          )}
        </div>
      )}
      {selected.length > 0 && (
        <div className="row between gap wrap">
          <span>{plural(selected.length, "video")} selected</span>
          <button className="btn primary" disabled={starting} onClick={() => void start()}>{starting ? <Spinner /> : <Icon name="download" />}Download {selected.length > 1 ? `${selected.length} videos` : "video"}{removeBg ? " and remove background" : ""}</button>
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ page */
export default function Videos() {
  const toast = useToast();
  const confirm = useConfirm();
  const { currentId } = useProjects();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("");
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [open, setOpen] = useState<number | null>(() => Number(params.get("open")) || null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const caps = useApi(() => api.videoCaps(), [], { live: false });
  const settings = useApi(() => api.settings(), [], { live: false });
  const list = useApi(() => api.videos({ q: q || undefined, status: filter || undefined }), [q, filter]);
  const jobs = useApi(() => api.jobs("running,queued"), []);
  const active = (jobs.data ?? []).filter((j) => j.job_type === "video_download" || j.job_type === "video_bg");

  const defaults = useMemo(() => {
    const s = settings.data?.values;
    if (!s) return { quality: "1080", bg: DEFAULT_BG };
    return {
      quality: String(s["video.quality"]),
      bg: { format: s["video.bg_format"] as VideoFormat, color: String(s["video.bg_color"]), smooth: Number(s["video.bg_smooth"]),
            max_side: Number(s["video.bg_max_side"]), fps_cap: Number(s["video.bg_fps_cap"]) } as VideoBgOptions,
    };
  }, [settings.data]);

  const videos = list.data ?? [];
  const ready = videos.filter((v) => v.status === "ready");
  const toggle = (id: number) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const chosen = ready.filter((v) => sel.has(v.id));

  const openVideo = (id: number | null) => {
    setOpen(id);
    const next = new URLSearchParams(params);
    if (id) next.set("open", String(id)); else next.delete("open");
    setParams(next, { replace: true });
  };

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    setBusy(true);
    for (const f of Array.from(files)) {
      try { await api.importVideo(f, currentId); toast(`Added ${f.name}`, "success"); } catch (e) { toast(`${f.name}: ${e instanceof Error ? e.message : "failed"}`, "error"); }
    }
    setBusy(false);
    void list.reload();
  };
  const processSelected = async () => {
    setBusy(true);
    try {
      await api.removeVideoBackground(chosen.map((v) => v.id), defaults.bg, currentId);
      toast(`Removing the background from ${plural(chosen.length, "video")}.`, "success");
      setSel(new Set());
    } catch (e) { toast(e instanceof Error ? e.message : "Could not start", "error"); } finally { setBusy(false); }
  };
  const deleteSelected = async () => {
    if (!(await confirm({ title: `Delete ${plural(sel.size, "video")}?`, message: "Originals and results are removed from disk.", confirmLabel: "Delete", danger: true }))) return;
    try { await api.deleteVideos([...sel]); setSel(new Set()); toast("Deleted", "success"); void list.reload(); } catch (e) { toast(e instanceof Error ? e.message : "Delete failed", "error"); }
  };

  const [updating, setUpdating] = useState(false);
  const updateDownloader = async () => {
    setUpdating(true);
    try {
      const r = await api.updateDownloader();
      toast(r.restart_required ? `Downloader updated to ${r.after}. Close and reopen ImageForge to use it.` : `The downloader is already up to date (${r.after}).`, "success");
    } catch (e) { toast(e instanceof Error ? e.message : "Update failed", "error"); } finally { setUpdating(false); }
  };

  const missing = caps.data && (!caps.data.ffmpeg || !caps.data.yt_dlp);

  return (
    <div className="page">
      <PageHead title="Videos" sub="Download videos from web pages, then cut out the background frame by frame on your own GPU.">
        <button className="btn ghost" disabled={updating} onClick={() => void updateDownloader()} title="Websites change often. If a site stops working, update the downloader engine.">{updating ? <Spinner /> : <Icon name="retry" />}Update downloader{caps.data?.yt_dlp ? ` (${caps.data.yt_dlp})` : ""}</button>
        <button className="btn" disabled={busy} onClick={() => fileRef.current?.click()}><Icon name="upload" />Add from computer</button>
        <input ref={fileRef} type="file" accept="video/*,.mkv,.mov,.m4v" multiple hidden onChange={(e) => { void importFiles(e.target.files); e.target.value = ""; }} />
      </PageHead>

      <div className="stack">
        {missing && (
          <div className="alert error">
            <strong>Video components are missing.</strong> {caps.data?.ffmpeg_error ?? "The downloader (yt-dlp) is not installed."} Close ImageForge and run <code>START_HERE.bat</code> again; it installs them automatically.
          </div>
        )}

        <Finder caps={caps.data} settingsDefaults={defaults} />

        {active.length > 0 && (
          <section className="card stack">
            <div className="card-head"><h2>In progress</h2><Link to="/jobs">Job Queue</Link></div>
            {active.map((j) => (
              <div key={j.id}>
                <div className="row between gap"><strong>{j.title}</strong><span className="small muted">{j.status === "queued" ? "Queued" : `${Math.round(j.progress * 100)}%`}</span></div>
                <ProgressBar value={j.progress} />
                <div className="small muted ellipsis" style={{ marginTop: 4 }}>{j.current_item ?? ""}</div>
              </div>
            ))}
          </section>
        )}

        <section className="stack">
          <div className="card-head"><h2>Video library</h2></div>
          <div className="toolbar">
            <input className="input" style={{ maxWidth: 280 }} placeholder="Search videos..." value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search videos" />
            <div className="seg">{([["", "All"], ["processed", "Background removed"], ["none", "Original only"], ["failed", "Failed"]] as [string, string][]).map(([k, l]) => <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>{l}</button>)}</div>
            <span className="grow" />
            {sel.size > 0 && (
              <>
                <span className="small muted">{sel.size} selected</span>
                <button className="btn primary sm" disabled={busy || chosen.length === 0} onClick={() => void processSelected()}><Icon name="wand" size={15} />Remove background</button>
                <button className="btn danger sm" onClick={() => void deleteSelected()}><Icon name="trash" size={15} />Delete</button>
              </>
            )}
          </div>
          {list.loading && !list.data && <Loading />}
          {list.error && <ErrorBox message={list.error} onRetry={() => void list.reload()} />}
          {list.data && videos.length === 0 && <Empty title="No videos yet">Paste a link above, or add a video file from your computer.</Empty>}
          <div className="grid videos">
            {videos.map((v) => {
              const showResult = v.processing_status === "done" && v.processed_thumb_url;
              return (
                <div key={v.id} className={`tile ${sel.has(v.id) ? "selected" : ""}`} onClick={() => openVideo(v.id)} role="button" tabIndex={0}
                  onKeyDown={(e) => { if (e.key === "Enter") openVideo(v.id); }}>
                  <label className="pick" onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.has(v.id)} onChange={() => toggle(v.id)} aria-label={`Select ${v.name}`} /></label>
                  <div className="corner"><VideoBadge v={v} /></div>
                  <div className={`thumb ${showResult ? "checker" : ""}`}>
                    {v.thumb_url || showResult ? <img src={showResult ? v.processed_thumb_url! : v.thumb_url!} alt={v.name} loading="lazy" /> : <Icon name="video" size={32} />}
                    {v.duration ? <span className="vdur">{clock(v.duration)}</span> : null}
                  </div>
                  <div className="meta">
                    <div className="name ellipsis" title={v.title ?? v.name}>{v.title || v.name}</div>
                    <div className="small muted">{v.width && v.height ? `${v.width}×${v.height} · ` : ""}{(v.file_format ?? "").toUpperCase()}{v.file_size ? ` · ${bytes(v.file_size)}` : ""}</div>
                    {v.processing_status === "processing" && <ProgressBar value={v.processing_progress} />}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {open !== null && <VideoDrawer id={open} caps={caps.data} onClose={() => openVideo(null)} />}
    </div>
  );
}
