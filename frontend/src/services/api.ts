import type {
  Asset, AssetQuery, Dashboard, Job, ModelStatus, Project, ScanResults, SettingsResponse, SettingValue, SystemStatus,
  UpscaleOptions, UpscaleStatus, UrlValidation, Video, VideoBgOptions, VideoCaps, VideoItem, VideoProbe,
} from "../types";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d))).join("; ");
  }
  return "Request failed";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError("Cannot reach the ImageForge backend. Is it still running?", 0);
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body && "detail" in body) msg = describe(body.detail);
    } catch { /* body was not JSON */ }
    throw new ApiError(msg, res.status);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

function qs(params: Record<string, unknown>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    p.set(k, Array.isArray(v) ? v.join(",") : String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

async function download(path: string, init: RequestInit, fallbackName: string): Promise<void> {
  const res = await fetch(path, init).catch(() => {
    throw new ApiError("Cannot reach the ImageForge backend.", 0);
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = describe((await res.json()).detail); } catch { /* ignore */ }
    throw new ApiError(msg, res.status);
  }
  const cd = res.headers.get("content-disposition") ?? "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = m?.[1] ?? fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

export const api = {
  status: () => request<SystemStatus>("/api/system/status"),
  dashboard: () => request<Dashboard>("/api/dashboard"),
  openFolder: (which: string) => request<{ opened: string }>("/api/system/open-folder", json("POST", { which })),
  clearCache: () => request<{ removed: number }>("/api/system/clear-cache", json("POST")),

  settings: () => request<SettingsResponse>("/api/settings"),
  saveSettings: (values: Record<string, SettingValue>) =>
    request<{ values: Record<string, SettingValue> }>("/api/settings", json("PATCH", { values })),
  resetSettings: () => request<{ values: Record<string, SettingValue> }>("/api/settings/reset", json("POST")),

  validateUrls: (text: string) => request<UrlValidation>("/api/extraction/validate", json("POST", { text })),
  scan: (urls: string[], opts: { project_id?: number; mode: "select" | "quick"; remove_background: boolean }) =>
    request<{ job_id: number; accepted: string[]; duplicates: string[]; invalid: unknown[] }>("/api/extraction/scan", json("POST", { urls, ...opts })),
  scanResults: (jobId: number) => request<ScanResults>(`/api/extraction/jobs/${jobId}`),
  selectCandidate: (candidate_id: number, selected = true) =>
    request<{ ok: boolean }>("/api/extraction/select", json("POST", { candidate_id, selected })),
  downloadCandidates: (body: { candidate_ids?: number[]; job_id?: number; project_id?: number; remove_background: boolean }) =>
    request<{ job_id: number }>("/api/extraction/download", json("POST", body)),

  removeBackground: (asset_ids: number[], project_id?: number) =>
    request<{ job_id: number }>("/api/processing/background-removal", json("POST", { asset_ids, project_id })),
  modelStatus: () => request<ModelStatus>("/api/processing/model"),
  loadModel: () => request<ModelStatus>("/api/processing/model/load", json("POST")),
  unloadModel: () => request<ModelStatus>("/api/processing/model/unload", json("POST")),

  assets: (q: AssetQuery) => request<{ total: number; items: Asset[] }>(`/api/assets${qs({ ...q })}`),
  asset: (id: number) => request<Asset>(`/api/assets/${id}`),
  patchAsset: (id: number, body: { name?: string; tags?: string[] }) => request<Asset>(`/api/assets/${id}`, json("PATCH", body)),
  deleteAssets: (ids: number[]) => request<{ deleted: number }>("/api/assets/delete", json("POST", { ids, confirm: true })),
  tags: () => request<{ name: string; count: number }[]>("/api/tags"),
  importFiles: (files: File[], project_id?: number) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (project_id) fd.append("project_id", String(project_id));
    return request<{ assets: Asset[]; errors: { name: string; message: string }[]; duplicates: number }>("/api/assets/import", { method: "POST", body: fd });
  },
  exportAssets: (asset_ids: number[], kind: "processed" | "original" | "both" | "best") =>
    download("/api/assets/export", json("POST", { asset_ids, kind }), "imageforge-export.zip"),

  projects: () => request<Project[]>("/api/projects"),
  project: (id: number) => request<Project>(`/api/projects/${id}`),
  createProject: (name: string, description = "") => request<Project>("/api/projects", json("POST", { name, description })),
  patchProject: (id: number, body: { name?: string; description?: string }) => request<Project>(`/api/projects/${id}`, json("PATCH", body)),
  deleteProject: (id: number) => request<{ deleted: boolean }>(`/api/projects/${id}?confirm=true`, { method: "DELETE" }),
  exportProject: (id: number, kind: "processed" | "original" | "both") =>
    download(`/api/projects/${id}/export?kind=${kind}`, { method: "POST" }, "imageforge-project.zip"),

  videoCaps: () => request<VideoCaps>("/api/videos/capabilities"),
  probeVideo: (url: string, deep: boolean) => request<VideoProbe>("/api/videos/probe", json("POST", { url, deep })),
  downloadVideos: (body: { items: VideoItem[]; project_id?: number; quality: string; remove_background: boolean; bg_options?: VideoBgOptions }) =>
    request<{ job_id: number }>("/api/videos/download", json("POST", body)),
  videos: (q: { q?: string; status?: string; project_id?: number; sort?: string }) => request<Video[]>(`/api/videos${qs({ ...q })}`),
  video: (id: number) => request<Video>(`/api/videos/${id}`),
  removeVideoBackground: (video_ids: number[], options: VideoBgOptions, project_id?: number) =>
    request<{ job_id: number }>("/api/videos/remove-background", json("POST", { video_ids, options, project_id })),
  deleteVideos: (ids: number[]) => request<{ deleted: number }>("/api/videos/delete", json("POST", { ids, confirm: true })),
  renameVideo: (id: number, name: string) => request<Video>(`/api/videos/${id}`, json("PATCH", { name })),
  importVideo: (file: File, project_id?: number) => {
    const fd = new FormData();
    fd.append("file", file);
    if (project_id) fd.append("project_id", String(project_id));
    return request<Video>("/api/videos/import", { method: "POST", body: fd });
  },
  upscaleStatus: () => request<UpscaleStatus>("/api/upscale/status"),
  upscaleImages: (asset_ids: number[], options: UpscaleOptions, project_id?: number) =>
    request<{ job_id: number }>("/api/upscale/images", json("POST", { asset_ids, options, project_id })),
  upscaleVideos: (video_ids: number[], options: UpscaleOptions, project_id?: number) =>
    request<{ job_id: number }>("/api/upscale/videos", json("POST", { video_ids, options, project_id })),
  updateDownloader: () => request<{ before: string | null; after: string | null; restart_required: boolean }>("/api/videos/update-downloader", json("POST")),

  job: (id: number) => request<Job>(`/api/jobs/${id}`),
  jobs: (status?: string) => request<Job[]>(`/api/jobs${qs({ status, limit: 200 })}`),
  cancelJob: (id: number) => request<Job>(`/api/jobs/${id}/cancel`, json("POST")),
  retryJob: (id: number) => request<Job>(`/api/jobs/${id}/retry`, json("POST")),
  clearJobs: (includeFailed: boolean) => request<{ deleted: number }>(`/api/jobs?confirm=true&include_failed=${includeFailed}`, { method: "DELETE" }),
};
