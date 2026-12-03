import { FormEvent, useState } from "react";
import { api } from "../services/api";
import type { Project } from "../types";
import { useProjects } from "../hooks/projects";
import { useToast } from "../hooks/ui";
import { Modal } from "./common";

export function ProjectModal({ project, onClose, onSaved }: { project?: Project; onClose: () => void; onSaved?: (p: Project) => void }) {
  const toast = useToast();
  const { reload, setCurrentId } = useProjects();
  const [name, setName] = useState(project?.name ?? "");
  const [description, setDescription] = useState(project?.description ?? "");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      const saved = project ? await api.patchProject(project.id, { name, description }) : await api.createProject(name, description);
      await reload();
      if (!project) setCurrentId(saved.id);
      toast(project ? "Project updated" : `Project "${saved.name}" created`, "success");
      onSaved?.(saved);
      onClose();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Could not save the project", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={project ? "Rename project" : "New project"} onClose={onClose} size="small">
      <form className="stack" onSubmit={submit}>
        <div className="field">
          <label htmlFor="pname">Name</label>
          <input id="pname" className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={120} placeholder="e.g. Spring catalogue" />
        </div>
        <div className="field">
          <label htmlFor="pdesc">Description <span className="faint">(optional)</span></label>
          <input id="pdesc" className="input" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={1000} />
        </div>
        <div className="row end gap">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !name.trim()}>{project ? "Save" : "Create project"}</button>
        </div>
      </form>
    </Modal>
  );
}
