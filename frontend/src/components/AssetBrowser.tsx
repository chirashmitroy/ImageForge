import { KeyboardEvent, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { useProjects } from "../hooks/projects";
import { api } from "../services/api";
import { bytes, dateTime, dims, duration, plural, timeAgo } from "../services/format";
import type { Asset } from "../types";
import { AssetTile } from "./AssetTile";
import { Drawer, Empty, ErrorBox, Loading, ProcessingBadge } from "./common";
import { Icon } from "./icons";
import { ImageViewer } from "./ImageViewer";

const PAGE = 60;

interface Props { fixedProjectId?: number }

export function AssetBrowser({ fixedProjectId }: Props) {
  const nav = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();

  const [q, setQ] = useState("");
  const [project, setProject] = useState<number | "">("");
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [format, setFormat] = useState("");
  const [minWidth, setMinWidth] = useState("");
  const [tag, setTag] = useState("");
  const [origin, setOrigin] = useState(params.get("origin") ?? "");
  const [sort, setSort] = useState("created");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [view, setView] = useState<"grid" | "list">("grid");
  const [limit, setLimit] = useState(PAGE);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [debouncedQ, setDebouncedQ] = useState("");

  useEffect(() => { const t = window.setTimeout(() => setDebouncedQ(q), 250); return () => window.clearTimeout(t); }, [q]);
  useEffect(() => { setLimit(PAGE); }, [debouncedQ, project, status, format, minWidth, tag, origin, sort, order, fixedProjectId]);

  const pid = fixedProjectId ?? (project === "" ? undefined : project);
  const list = useApi(() => api.assets({
    q: debouncedQ, project_id: pid, status, format, min_width: minWidth ? Number(minWidth) : undefined, tag, origin, sort, order, limit,
  }), [debouncedQ, pid, status, format, minWidth, tag, origin, sort, order, limit]);
  const tags = useApi(() => api.tags(), []);

  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const openId = Number(params.get("asset")) || null;
  const filtersActive = Boolean(debouncedQ || status || format || minWidth || tag || origin || (!fixedProjectId && project !== ""));

  const toggle = (a: Asset) => setSelected((prev) => { const n = new Set(prev); if (n.has(a.id)) n.delete(a.id); else n.add(a.id); return n; });
  const openAsset = (a: Asset) => setParams((p) => { const n = new URLSearchParams(p); n.set("asset", String(a.id)); return n; });
  const closeAsset = () => setParams((p) => { const n = new URLSearchParams(p); n.delete("asset"); return n; }, { replace: true });
  const clearFilters = () => { setQ(""); setProject(""); setStatus(""); setFormat(""); setMinWidth(""); setTag(""); setOrigin(""); setParams({}, { replace: true }); };

  const ids = useMemo(() => [...selected], [selected]);
  const removeBg = async () => {
    try { await api.removeBackground(ids); toast(`Queued ${plural(ids.length, "image")} for background removal`, "success"); setSelected(new Set()); }
    catch (e) { toast(e instanceof Error ? e.message : "Could not queue", "error"); }
  };
  const exportSel = async (kind: "processed" | "original" | "both" | "best") => {
    try { await api.exportAssets(ids, kind); } catch (e) { toast(e instanceof Error ? e.message : "Export failed", "error"); }
  };
  const del = async () => {
    if (!(await confirm({ title: `Delete ${plural(ids.length, "asset")}?`, message: "The original and transparent files are permanently removed from disk.", confirmLabel: "Delete", danger: true }))) return;
    try { const r = await api.deleteAssets(ids); toast(`Deleted ${plural(r.deleted, "asset")}`, "success"); setSelected(new Set()); void list.reload(); }
    catch (e) { toast(e instanceof Error ? e.message : "Delete failed", "error"); }
  };

  return (
    <div>
      <div className="toolbar">
        <input className="input" style={{ minWidth: 220 }} placeholder="Search name or source..." value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search" />
        {!fixedProjectId && (
          <select className="select" value={project} onChange={(e) => setProject(e.target.value ? Number(e.target.value) : "")} aria-label="Project">
            <option value="">All projects</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
        <select className="select" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Processing status">
          <option value="">Any status</option><option value="none">Original only</option><option value="done">Transparent</option>
          <option value="queued">Queued</option><option value="processing">Processing</option><option value="failed">Failed</option>
        </select>
        <select className="select" value={format} onChange={(e) => setFormat(e.target.value)} aria-label="File type">
          <option value="">Any type</option><option value="jpg">JPG</option><option value="png">PNG</option><option value="webp">WebP</option><option value="gif">GIF</option>
        </select>
        <select className="select" value={minWidth} onChange={(e) => setMinWidth(e.target.value)} aria-label="Minimum width">
          <option value="">Any width</option><option value="500">≥ 500 px</option><option value="1000">≥ 1000 px</option><option value="2000">≥ 2000 px</option><option value="4000">≥ 4000 px</option>
        </select>
        <select className="select" value={tag} onChange={(e) => setTag(e.target.value)} aria-label="Tag">
          <option value="">Any tag</option>
          {(tags.data ?? []).map((t) => <option key={t.name} value={t.name}>{t.name} ({t.count})</option>)}
        </select>
        <select className="select" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort by">
          <option value="created">Date added</option><option value="resolution">Resolution</option><option value="size">File size</option><option value="name">Name</option>
        </select>
        <button className="btn icon" onClick={() => setOrder(order === "desc" ? "asc" : "desc")} title={order === "desc" ? "Descending" : "Ascending"} aria-label="Toggle sort order">{order === "desc" ? "↓" : "↑"}</button>
        <span className="right" />
        {filtersActive && <button className="btn ghost sm" onClick={clearFilters}>Clear filters</button>}
        <button className="btn sm" onClick={() => setSelected(selected.size === items.length ? new Set() : new Set(items.map((a) => a.id)))} disabled={items.length === 0}>
          {selected.size === items.length && items.length > 0 ? "Select none" : "Select all"}
        </button>
        <div className="seg">
          <button className={view === "grid" ? "on" : ""} onClick={() => setView("grid")} aria-label="Grid view"><Icon name="grid" size={15} /></button>
          <button className={view === "list" ? "on" : ""} onClick={() => setView("list")} aria-label="List view"><Icon name="list" size={15} /></button>
        </div>
      </div>

      {list.loading && !list.data && <Loading />}
      {list.error && <ErrorBox message={list.error} onRetry={() => void list.reload()} />}
      {list.data && items.length === 0 && (
        filtersActive
          ? <Empty title="No matching assets" action={<button className="btn" onClick={clearFilters}>Clear filters</button>}>Try different filters.</Empty>
          : <Empty title="No assets yet" action={<button className="btn primary" onClick={() => nav("/extractor")}>Extract images</button>}>Extract images from a web page or import local files.</Empty>
      )}

      {items.length > 0 && view === "grid" && (
        <div className="grid assets">
          {items.map((a) => <AssetTile key={a.id} asset={a} selected={selected.has(a.id)} onToggle={toggle} onOpen={openAsset} />)}
        </div>
      )}
      {items.length > 0 && view === "list" && (
        <div className="card flush">
          <table className="table">
            <thead><tr><th style={{ width: 36 }} /><th>Image</th><th>Dimensions</th><th>Type</th><th>Size</th><th>Status</th><th>Added</th></tr></thead>
            <tbody>
              {items.map((a) => (
                <tr key={a.id} className="clickable" onClick={() => openAsset(a)}>
                  <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={selected.has(a.id)} onChange={() => toggle(a)} aria-label={`Select ${a.name}`} /></td>
                  <td><div className="row gap"><div className={`list-thumb ${a.processed_thumb_url ? "checker" : ""}`}><img src={a.processed_thumb_url ?? a.thumb_url} alt="" loading="lazy" /></div><span className="ellipsis" style={{ maxWidth: 280 }}>{a.name}</span></div></td>
                  <td>{dims(a.width, a.height)}</td><td>{(a.file_format ?? "").toUpperCase()}</td><td>{bytes(a.file_size)}</td>
                  <td><ProcessingBadge status={a.processing_status} /></td><td className="muted">{timeAgo(a.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > items.length && (
        <div className="row" style={{ justifyContent: "center", marginTop: 16 }}>
          <button className="btn" onClick={() => setLimit(limit + PAGE)}>Load more ({items.length} of {total})</button>
        </div>
      )}
      {total > 0 && <div className="small muted" style={{ marginTop: 12, textAlign: "center" }}>{plural(total, "asset")}</div>}

      {selected.size > 0 && (
        <div className="actionbar">
          <strong>{selected.size} selected</strong>
          <button className="btn blue" onClick={() => nav(`/remover?assets=${ids.join(",")}`)}><Icon name="wand" />Open in Remover</button>
          <button className="btn" onClick={() => void removeBg()}>Remove background</button>
          <button className="btn" onClick={() => void exportSel("best")}><Icon name="download" />Export</button>
          <button className="btn" onClick={() => void exportSel("both")}>Export all</button>
          <button className="btn danger" onClick={() => void del()}><Icon name="trash" />Delete</button>
          <button className="btn ghost" onClick={() => setSelected(new Set())}>Clear</button>
        </div>
      )}

      {openId && <AssetDrawer id={openId} onClose={closeAsset} onDeleted={() => { closeAsset(); void list.reload(); }} />}
    </div>
  );
}

function AssetDrawer({ id, onClose, onDeleted }: { id: number; onClose: () => void; onDeleted: () => void }) {
  const nav = useNavigate();
  const toast = useToast();
  const confirm = useConfirm();
  const { data: a, error, reload } = useApi(() => api.asset(id), [id]);
  const allTags = useApi(() => api.tags(), []);
  const [tagText, setTagText] = useState("");
  const [name, setName] = useState("");
  const [mode, setMode] = useState<"slider" | "after" | "before">("slider");
  useEffect(() => { if (a) setName(a.name); }, [a?.id, a?.name]); // eslint-disable-line react-hooks/exhaustive-deps

  const saveTags = async (next: string[]) => {
    try { await api.patchAsset(id, { tags: next }); void reload(); void allTags.reload(); } catch (e) { toast(e instanceof Error ? e.message : "Could not save tags", "error"); }
  };
  const addTag = (e: KeyboardEvent<HTMLInputElement>) => {
    if ((e.key === "Enter" || e.key === ",") && tagText.trim() && a) {
      e.preventDefault();
      void saveTags([...a.tags, tagText.trim()]);
      setTagText("");
    }
  };
  const rename = async () => {
    if (!a || !name.trim() || name === a.name) return;
    try { await api.patchAsset(id, { name }); void reload(); } catch (e) { toast(e instanceof Error ? e.message : "Rename failed", "error"); }
  };
  const del = async () => {
    if (!(await confirm({ title: "Delete this asset?", message: "Its original and transparent files are permanently removed from disk.", confirmLabel: "Delete", danger: true }))) return;
    try { await api.deleteAssets([id]); toast("Asset deleted", "success"); onDeleted(); } catch (e) { toast(e instanceof Error ? e.message : "Delete failed", "error"); }
  };
  const reprocess = async () => {
    if (!a) return;
    try { await api.removeBackground([a.id], a.project_id); toast("Queued for background removal", "success"); void reload(); } catch (e) { toast(e instanceof Error ? e.message : "Could not queue", "error"); }
  };

  return (
    <Drawer title={a?.name ?? "Asset"} onClose={onClose}>
      {error && <ErrorBox message={error} />}
      {!a && !error && <Loading />}
      {a && (
        <>
          <div className="row between wrap gap">
            <ProcessingBadge status={a.processing_status} />
            {a.processed_url && (
              <div className="seg">
                <button className={mode === "slider" ? "on" : ""} onClick={() => setMode("slider")}>Compare</button>
                <button className={mode === "after" ? "on" : ""} onClick={() => setMode("after")}>Transparent</button>
                <button className={mode === "before" ? "on" : ""} onClick={() => setMode("before")}>Original</button>
              </div>
            )}
          </div>
          <ImageViewer before={a.original_url} after={a.processed_url} mode={a.processed_url ? mode : "before"} height="40vh" />
          {a.processing_status === "failed" && <div className="alert error">{a.error_message}</div>}
          <div className="row gap wrap">
            <button className="btn primary" onClick={() => void reprocess()} disabled={a.processing_status === "queued" || a.processing_status === "processing"}><Icon name="wand" />{a.has_processed ? "Reprocess" : "Remove background"}</button>
            <button className="btn" onClick={() => nav(`/remover?assets=${a.id}`)}>Open in Remover</button>
            <a className="btn" href={`${a.original_url}?download=1`}><Icon name="download" />Original</a>
            {a.has_processed && <a className="btn" href={`/api/assets/${a.id}/processed?download=1`}><Icon name="download" />PNG</a>}
          </div>
          <div className="field">
            <label htmlFor="aname">Name</label>
            <input id="aname" className="input" value={name} onChange={(e) => setName(e.target.value)} onBlur={() => void rename()} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
          </div>
          <div className="field">
            <label htmlFor="atags"><Icon name="tag" size={14} /> Tags</label>
            <div className="chips">
              {a.tags.map((t) => <span key={t} className="chip">{t}<button aria-label={`Remove tag ${t}`} onClick={() => void saveTags(a.tags.filter((x) => x !== t))}>×</button></span>)}
            </div>
            <input id="atags" className="input" list="taglist" placeholder="Add a tag and press Enter" value={tagText} onChange={(e) => setTagText(e.target.value)} onKeyDown={addTag} />
            <datalist id="taglist">{(allTags.data ?? []).map((t) => <option key={t.name} value={t.name} />)}</datalist>
          </div>
          <dl className="kv">
            <dt>Dimensions</dt><dd>{dims(a.width, a.height)}</dd>
            <dt>Original file</dt><dd>{(a.file_format ?? "").toUpperCase()} · {bytes(a.file_size)}</dd>
            <dt>Source page</dt><dd>{a.source_page_url ? <a href={a.source_page_url} target="_blank" rel="noreferrer noopener" style={{ wordBreak: "break-all" }}>{a.source_page_url}</a> : <span className="muted">Imported from disk</span>}</dd>
            {a.source_image_url && <><dt>Image URL</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{a.source_image_url}</dd></>}
            <dt>Added</dt><dd>{dateTime(a.created_at)}{a.download_ms !== null ? ` · downloaded in ${duration(a.download_ms)}` : ""}</dd>
            {a.has_processed && <><dt>Processed</dt><dd>{dateTime(a.processed_at)} · {duration(a.processing_ms)}</dd><dt>Model</dt><dd>{a.model_name} · {a.provider?.replace("ExecutionProvider", "")}</dd></>}
            {a.sha256 && <><dt>SHA-256</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{a.sha256.slice(0, 32)}…</dd></>}
          </dl>
          <button className="btn danger" onClick={() => void del()}><Icon name="trash" />Delete asset</button>
        </>
      )}
    </Drawer>
  );
}
