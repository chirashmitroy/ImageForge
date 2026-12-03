import { NavLink, Outlet } from "react-router-dom";
import { Icon } from "../components/icons";
import { useEvents } from "../hooks/events";
import { useApi } from "../hooks/useApi";
import { useProjects } from "../hooks/projects";
import { api } from "../services/api";

const NAV = [
  { to: "/", label: "Dashboard", icon: "dashboard", end: true },
  { to: "/extractor", label: "Image Extractor", icon: "extract" },
  { to: "/remover", label: "Background Remover", icon: "wand" },
  { to: "/videos", label: "Videos", icon: "video" },
  { to: "/upscale", label: "Upscaler", icon: "upscale" },
  { to: "/library", label: "Asset Library", icon: "library" },
  { to: "/projects", label: "Projects", icon: "folder" },
  { to: "/jobs", label: "Job Queue", icon: "queue" },
  { to: "/settings", label: "Settings", icon: "settings" },
];

export function Layout() {
  const { connected } = useEvents();
  const { data: status } = useApi(() => api.status(), []);
  const { current } = useProjects();
  const active = (status?.jobs.running ?? 0) + (status?.jobs.queued ?? 0);
  const model = status?.model;
  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">IF</div>
          <div>ImageForge<small>Studio · local</small></div>
        </div>
        <nav className="nav" aria-label="Main">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}>
              <Icon name={n.icon} />
              {n.label}
              {n.to === "/jobs" && active > 0 && <span className="badge blue count">{active}</span>}
              {n.to === "/jobs" && active === 0 && (status?.jobs.failed ?? 0) > 0 && <span className="badge red count">{status?.jobs.failed}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          {current && <div className="ellipsis" title={current.name}><Icon name="folder" size={13} /> {current.name}</div>}
          <div title={model?.loaded ? `${model.model} on ${model.provider}` : "The model loads on first use"}>
            <span className={`dot ${model?.loaded ? "on" : ""}`} />
            {model?.loaded ? (model.provider === "CUDAExecutionProvider" ? "GPU model ready" : "CPU model ready") : "Model idle"}
          </div>
          <div><span className={`dot ${connected ? "on" : "off"}`} />{connected ? "Backend connected" : "Reconnecting..."}</div>
        </div>
      </aside>
      <main className="main"><Outlet /></main>
    </div>
  );
}
