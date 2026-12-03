import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Loading, PageHead } from "../components/common";
import { Icon } from "../components/icons";
import { ProjectModal } from "../components/ProjectModal";
import { useProjects } from "../hooks/projects";
import { useConfirm, useToast } from "../hooks/ui";
import { api } from "../services/api";
import { plural, timeAgo } from "../services/format";
import type { Project } from "../types";

export default function Projects() {
  const nav = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const { projects, current, setCurrentId, reload } = useProjects();
  const [editing, setEditing] = useState<Project | "new" | null>(null);

  const remove = async (p: Project) => {
    const ok = await confirm({
      title: `Delete "${p.name}"?`,
      message: `This permanently deletes ${plural(p.asset_count, "asset")} and their files from disk.`,
      confirmLabel: "Delete project", danger: true,
    });
    if (!ok) return;
    try { await api.deleteProject(p.id); toast("Project deleted", "success"); await reload(); }
    catch (e) { toast(e instanceof Error ? e.message : "Could not delete", "error"); }
  };

  return (
    <div className="page">
      <PageHead title="Projects" sub="Group related extractions and cut-outs.">
        <button className="btn primary" onClick={() => setEditing("new")}><Icon name="plus" />New project</button>
      </PageHead>
      {projects.length === 0 && <Loading />}
      {projects.length > 0 && (
        <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))" }}>
          {projects.map((p) => (
            <div key={p.id} className="card flush" style={p.id === current?.id ? { borderColor: "var(--yellow)" } : undefined}>
              <Link to={`/projects/${p.id}`} style={{ color: "inherit", textDecoration: "none", display: "block" }}>
                <div className="thumb checker" style={{ aspectRatio: "16 / 7" }}>
                  {p.cover_asset_id ? <img src={`/api/assets/${p.cover_asset_id}/thumb`} alt="" loading="lazy" style={{ objectFit: "cover" }} /> : <div className="muted small" style={{ display: "grid", placeItems: "center", height: "100%" }}>No images yet</div>}
                </div>
                <div style={{ padding: "12px 14px 4px" }}>
                  <div style={{ fontWeight: 650, fontSize: 15 }} className="ellipsis">{p.name}</div>
                  <div className="small muted ellipsis">{p.description || "No description"}</div>
                  <div className="small muted" style={{ marginTop: 6 }}>{plural(p.asset_count, "asset")} · {p.processed_count} transparent · updated {timeAgo(p.updated_at)}</div>
                </div>
              </Link>
              <div className="row gap-sm wrap" style={{ padding: "8px 14px 14px" }}>
                {p.id === current?.id ? <span className="badge yellow">Active</span> : <button className="btn sm" onClick={() => { setCurrentId(p.id); toast(`"${p.name}" is now the active project`, "success"); }}>Make active</button>}
                <button className="btn sm" onClick={() => nav(`/extractor?project=${p.id}`)}>Add URLs</button>
                <button className="btn sm ghost" onClick={() => setEditing(p)}>Rename</button>
                <button className="btn sm ghost danger" onClick={() => void remove(p)} disabled={projects.length <= 1} title={projects.length <= 1 ? "You need at least one project" : "Delete project"}><Icon name="trash" size={14} /></button>
              </div>
            </div>
          ))}
        </div>
      )}
      {editing && <ProjectModal project={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
