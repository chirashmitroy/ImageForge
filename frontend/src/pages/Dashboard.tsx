import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AssetTile } from "../components/AssetTile";
import { Empty, ErrorBox, JobBadge, Loading, PageHead, ProgressBar } from "../components/common";
import { Icon } from "../components/icons";
import { ProjectModal } from "../components/ProjectModal";
import { useProjects } from "../hooks/projects";
import { useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { bytes, plural, timeAgo } from "../services/format";

export default function Dashboard() {
  const nav = useNavigate();
  const toast = useToast();
  const { currentId } = useProjects();
  const { data, error, loading, reload } = useApi(() => api.dashboard(), []);
  const [creating, setCreating] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    const all = Array.from(files);
    const vids = all.filter((f) => f.type.startsWith("video/") || /\.(mp4|m4v|mov|webm|mkv|avi|flv|wmv|mpe?g|ogv|3gp|ts)$/i.test(f.name));
    if (vids.length) {
      let first: number | null = null;
      for (const f of vids) {
        try { const v = await api.importVideo(f, currentId); first ??= v.id; } catch (e) { toast(`${f.name}: ${e instanceof Error ? e.message : "failed"}`, "error"); }
      }
      if (first !== null) { nav(`/videos?open=${first}`); return; }
    }
    const rest = all.filter((f) => !vids.includes(f));
    if (!rest.length) return;
    try {
      const res = await api.importFiles(rest, currentId);
      res.errors.forEach((e) => toast(`${e.name}: ${e.message}`, "error"));
      if (res.assets.length) {
        toast(`Imported ${plural(res.assets.length, "image")}`, "success");
        nav(`/remover?assets=${res.assets.map((a) => a.id).join(",")}`);
      }
    } catch (e) {
      toast(e instanceof Error ? e.message : "Import failed", "error");
    }
  };

  if (loading && !data) return <div className="page"><PageHead title="Dashboard" /><Loading /></div>;
  if (!data) return <div className="page"><PageHead title="Dashboard" /><ErrorBox message={error ?? "No data"} onRetry={reload} /></div>;
  const { status, projects, recent_extracted, recent_processed, recent_jobs, failed_jobs } = data;
  const st = status.storage;
  const gpu = status.gpu;
  const m = status.model;

  return (
    <div className="page">
      <PageHead title="Dashboard" sub="Extract images, remove backgrounds locally, and keep everything organized.">
        <button className="btn primary" onClick={() => nav("/extractor")}><Icon name="extract" />Extract Images</button>
        <button className="btn" onClick={() => nav("/remover")}><Icon name="wand" />Remove Background</button>
        <button className="btn" onClick={() => nav("/videos")}><Icon name="video" />Videos</button>
        <button className="btn" onClick={() => fileRef.current?.click()}><Icon name="upload" />Import Images or Videos</button>
        <button className="btn" onClick={() => nav("/library")}><Icon name="library" />Open Asset Library</button>
        <button className="btn" onClick={() => setCreating(true)}><Icon name="plus" />Create Project</button>
        <input ref={fileRef} type="file" accept="image/*,video/*,.mkv,.mov" multiple hidden onChange={(e) => { void importFiles(e.target.files); e.target.value = ""; }} />
      </PageHead>

      <div className="stack">
        {failed_jobs.length > 0 && (
          <div className="alert warn">
            <strong>{plural(failed_jobs.length, "job")} need attention.</strong>{" "}
            {failed_jobs[0].title}: {failed_jobs[0].error_message}{" "}
            <Link to="/jobs">Open Job Queue</Link>
          </div>
        )}

        <div className="grid stats">
          <div className="card stat">
            <div className="label">GPU</div>
            <div className="value">{gpu ? gpu.name.replace("NVIDIA GeForce ", "") : "No NVIDIA GPU"}</div>
            {gpu ? (
              <>
                <ProgressBar value={gpu.vram_used_mb / gpu.vram_total_mb} />
                <div className="small muted" style={{ marginTop: 6 }}>{(gpu.vram_used_mb / 1024).toFixed(1)} / {(gpu.vram_total_mb / 1024).toFixed(0)} GB VRAM in use · driver {gpu.driver}</div>
              </>
            ) : <div className="small muted">Background removal will run on the CPU.</div>}
          </div>
          <div className="card stat">
            <div className="label">Background removal model</div>
            <div className="value">{m.loaded ? (m.provider === "CUDAExecutionProvider" ? "Ready · GPU" : "Ready · CPU") : m.model_file ? "Found · idle" : "Not found"}</div>
            <div className="small muted">
              {m.loaded ? `${m.model} (${m.engine}), loaded in ${((m.load_ms ?? 0) / 1000).toFixed(1)} s`
                : m.model_file ? "Loads automatically on the first job and stays in memory."
                : "Put bria-rmbg-2.0.onnx in the models folder, or pick another engine in Settings."}
            </div>
            {m.warning && <div className="small" style={{ color: "var(--amber)", marginTop: 6 }}>{m.warning}</div>}
            {!status.cuda_ready && gpu && <div className="small" style={{ color: "var(--amber)", marginTop: 6 }}>onnxruntime-gpu is not installed, so CUDA cannot be used.</div>}
          </div>
          <div className="card stat">
            <div className="label">Storage</div>
            <div className="value">{bytes(st.total)}</div>
            <div className="small muted">Originals {bytes(st.originals)} · Processed {bytes(st.processed)} · Videos {bytes(st.videos)} · Cache {bytes(st.cache)}</div>
          </div>
          <div className="card stat">
            <div className="label">Jobs</div>
            <div className="value">{status.jobs.running + status.jobs.queued} active</div>
            <div className="small muted">{status.jobs.completed} completed · {status.jobs.failed} failed · {status.counts.assets} assets · {status.counts.videos} videos</div>
          </div>
        </div>

        <div className="alert info small"><Icon name="link" size={14} /> {status.internet_note}</div>

        <section>
          <div className="card-head"><h2>Recent projects</h2><Link to="/projects">All projects</Link></div>
          <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))" }}>
            {projects.map((p) => (
              <Link key={p.id} to={`/projects/${p.id}`} className="card" style={{ color: "inherit", textDecoration: "none" }}>
                <div className="row gap">
                  <div className="list-thumb checker">{p.cover_asset_id && <img src={`/api/assets/${p.cover_asset_id}/thumb`} alt="" />}</div>
                  <div className="grow">
                    <div style={{ fontWeight: 650 }} className="ellipsis">{p.name}</div>
                    <div className="small muted">{plural(p.asset_count, "asset")} · {p.processed_count} transparent · {timeAgo(p.updated_at)}</div>
                  </div>
                </div>
              </Link>
            ))}
          </div>
        </section>

        <div className="grid two">
          <section className="card">
            <div className="card-head"><h2>Recently extracted</h2><Link to="/library?origin=web">Library</Link></div>
            {recent_extracted.length === 0 ? <Empty title="Nothing extracted yet">Paste a page URL in the Image Extractor.</Empty> : (
              <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))" }}>
                {recent_extracted.map((a) => <AssetTile key={a.id} asset={a} compact showProcessed={false} onOpen={() => nav(`/library?asset=${a.id}`)} />)}
              </div>
            )}
          </section>
          <section className="card">
            <div className="card-head"><h2>Recently processed</h2><Link to="/library?status=done">Library</Link></div>
            {recent_processed.length === 0 ? <Empty title="No transparent images yet">Run the Background Remover on any image.</Empty> : (
              <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))" }}>
                {recent_processed.map((a) => <AssetTile key={a.id} asset={a} compact onOpen={() => nav(`/library?asset=${a.id}`)} />)}
              </div>
            )}
          </section>
        </div>

        <section className="card">
          <div className="card-head"><h2>Recent activity</h2><Link to="/jobs">Job Queue</Link></div>
          {recent_jobs.length === 0 ? <div className="muted">No activity yet.</div> : (
            <table className="table">
              <tbody>
                {recent_jobs.map((j) => (
                  <tr key={j.id}>
                    <td style={{ width: "40%" }}>{j.title}</td>
                    <td><JobBadge job={j} /></td>
                    <td className="muted small ellipsis" style={{ maxWidth: 320 }}>{j.status === "running" ? j.current_item : j.error_message}</td>
                    <td className="muted small right">{timeAgo(j.completed_at ?? j.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
      {creating && <ProjectModal onClose={() => setCreating(false)} />}
    </div>
  );
}
