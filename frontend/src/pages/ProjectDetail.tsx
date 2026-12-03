import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { AssetBrowser } from "../components/AssetBrowser";
import { ErrorBox, Loading, PageHead } from "../components/common";
import { Icon } from "../components/icons";
import { ProjectModal } from "../components/ProjectModal";
import { useProjects } from "../hooks/projects";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { host, plural, timeAgo } from "../services/format";

export default function ProjectDetail() {
  const { id } = useParams();
  const pid = Number(id);
  const nav = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const { projects, reload: reloadProjects, setCurrentId } = useProjects();
  const { data: p, error, reload } = useApi(() => api.project(pid), [pid]);
  const [editing, setEditing] = useState(false);

  if (error) return <div className="page"><PageHead title="Project" /><ErrorBox message={error} /><Link to="/projects">Back to projects</Link></div>;
  if (!p) return <div className="page"><PageHead title="Project" /><Loading /></div>;

  const exportAll = (kind: "processed" | "original" | "both") => api.exportProject(pid, kind).catch((e) => toast(e.message, "error"));
  const remove = async () => {
    if (!(await confirm({ title: `Delete "${p.name}"?`, message: `This permanently deletes ${plural(p.asset_count, "asset")} and their files from disk.`, confirmLabel: "Delete project", danger: true }))) return;
    try { await api.deleteProject(pid); await reloadProjects(); toast("Project deleted", "success"); nav("/projects"); }
    catch (e) { toast(e instanceof Error ? e.message : "Could not delete", "error"); }
  };

  return (
    <div className="page">
      <PageHead title={p.name} sub={<>{p.description || "No description"} · {plural(p.asset_count, "asset")} · {p.processed_count} transparent · updated {timeAgo(p.updated_at)}</>}>
        <button className="btn primary" onClick={() => { setCurrentId(pid); nav(`/extractor?project=${pid}`); }}><Icon name="extract" />Add URLs</button>
        <button className="btn" onClick={() => exportAll("processed")} disabled={p.processed_count === 0}><Icon name="download" />Export PNGs</button>
        <button className="btn" onClick={() => exportAll("both")} disabled={p.asset_count === 0}>Export all</button>
        <button className="btn ghost" onClick={() => setEditing(true)}>Rename</button>
        <button className="btn danger" onClick={() => void remove()} disabled={projects.length <= 1}><Icon name="trash" />Delete</button>
      </PageHead>
      <div className="stack">
        <section className="card">
          <div className="card-head"><h2>Source pages</h2><span className="muted small">{plural(p.urls?.length ?? 0, "page")}</span></div>
          {(p.urls?.length ?? 0) === 0 ? <div className="muted">No pages yet. Use “Add URLs” to extract images into this project.</div> : (
            <table className="table"><tbody>
              {p.urls!.map((u) => (
                <tr key={u.url}>
                  <td className="ellipsis" style={{ maxWidth: 520 }}><a href={u.url} target="_blank" rel="noreferrer noopener">{host(u.url)}</a> <span className="faint small">{u.url}</span></td>
                  <td className="muted small right">{plural(u.assets, "image")}</td>
                </tr>
              ))}
            </tbody></table>
          )}
        </section>
        <AssetBrowser fixedProjectId={pid} />
      </div>
      {editing && <ProjectModal project={p} onClose={() => setEditing(false)} onSaved={() => void reload()} />}
    </div>
  );
}
