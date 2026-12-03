export type JobStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type JobType = "scan" | "download" | "background_removal" | "video_download" | "video_bg" | "upscale_image" | "upscale_video";
export type ProcessingStatus = "none" | "queued" | "processing" | "done" | "failed";

export interface Job {
  id: number;
  project_id: number | null;
  job_type: JobType;
  title: string;
  status: JobStatus;
  progress: number;
  current_item: string | null;
  total_items: number;
  done_items: number;
  failed_items: number;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  cancel_requested: boolean;
  failed: Record<string, string>;
  asset_ids: number[];
  video_ids: number[];
  output_dir: string | null;
  can_retry: boolean;
  can_cancel: boolean;
}

export interface Asset {
  id: number;
  project_id: number;
  name: string;
  origin: "web" | "import" | "upscale";
  source_page_url: string | null;
  source_image_url: string | null;
  width: number | null;
  height: number | null;
  file_format: string | null;
  file_size: number | null;
  sha256: string | null;
  processing_status: ProcessingStatus;
  model_name: string | null;
  provider: string | null;
  download_ms: number | null;
  processing_ms: number | null;
  error_message: string | null;
  created_at: string;
  processed_at: string | null;
  has_original: boolean;
  has_processed: boolean;
  original_url: string;
  thumb_url: string;
  processed_url: string | null;
  processed_thumb_url: string | null;
  tags: string[];
}

export interface Project {
  id: number;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  asset_count: number;
  processed_count: number;
  cover_asset_id: number | null;
  urls?: { url: string; assets: number }[];
}

export interface Candidate {
  id: number;
  image_url: string;
  source_type: string;
  method: string;
  width: number | null;
  height: number | null;
  file_format: string | null;
  file_size: number | null;
  score: number;
  reasons: string[];
  rank: number;
  status: "ok" | "failed" | "downloaded";
  error_message: string | null;
  selected: boolean;
  dup_of: number | null;
  upgraded_from: string | null;
  asset_id: number | null;
  preview_url: string;
  full_url: string;
}

export interface Scan {
  id: number;
  page_url: string;
  final_url: string | null;
  page_title: string | null;
  status: "pending" | "running" | "done" | "failed";
  error_message: string | null;
  adapters: string[];
  candidates: Candidate[];
}

export interface ScanResults {
  job: Job;
  scans: Scan[];
}

export interface ModelStatus {
  loaded: boolean;
  available_providers: string[];
  engine?: string;
  model?: string;
  provider?: string;
  warning?: string | null;
  load_ms?: number;
  model_file: string | null;
  problem?: string;
}

export interface SystemStatus {
  app: string;
  version: string;
  python: string;
  platform: string;
  data_dir: string;
  models_dir: string;
  gpu: { name: string; vram_total_mb: number; vram_used_mb: number; driver: string } | null;
  model: ModelStatus;
  cuda_ready: boolean;
  storage: { originals: number; processed: number; thumbnails: number; videos: number; cache: number; exports: number; total: number };
  counts: { projects: number; assets: number; processed: number; videos: number };
  jobs: Record<JobStatus, number>;
  internet_note: string;
}

export interface Dashboard {
  status: SystemStatus;
  projects: Project[];
  recent_extracted: Asset[];
  recent_processed: Asset[];
  recent_jobs: Job[];
  failed_jobs: Job[];
}

export interface SettingSpec {
  key: string;
  group: string;
  type: "bool" | "int" | "string" | "select";
  default: string | number | boolean;
  label: string;
  help: string;
  options: string[] | null;
  min: number | null;
  max: number | null;
}

export type SettingValue = string | number | boolean;

export interface SettingsResponse {
  schema: SettingSpec[];
  groups: { id: string; label: string }[];
  values: Record<string, SettingValue>;
}

export interface UrlValidation {
  valid: string[];
  duplicates: string[];
  invalid: { input: string; reason: string }[];
}

export interface AssetQuery {
  q?: string;
  project_id?: number;
  status?: string;
  format?: string;
  min_width?: number;
  tag?: string;
  origin?: string;
  sort?: string;
  order?: string;
  limit?: number;
  offset?: number;
  ids?: number[];
}

/* ------------------------------------------------------------------ videos */
export type VideoFormat = "webm_alpha" | "mov_alpha" | "mp4_color" | "mp4_matte";

export interface Video {
  id: number;
  project_id: number;
  name: string;
  title: string | null;
  origin: "web" | "import" | "upscale";
  source_page_url: string | null;
  source_video_url: string | null;
  extractor: string | null;
  width: number | null;
  height: number | null;
  duration: number | null;
  fps: number | null;
  has_audio: boolean;
  file_format: string | null;
  file_size: number | null;
  processed_size: number | null;
  processed_format: VideoFormat | null;
  status: "queued" | "downloading" | "ready" | "failed";
  processing_status: ProcessingStatus;
  processing_progress: number;
  model_name: string | null;
  provider: string | null;
  processing_ms: number | null;
  error_message: string | null;
  created_at: string;
  processed_at: string | null;
  original_url: string | null;
  processed_url: string | null;
  thumb_url: string | null;
  processed_thumb_url: string | null;
}

export interface VideoItem {
  id: string;
  kind: "ytdlp" | "direct" | "hls" | "dash";
  url: string;
  page_url: string | null;
  referer: string | null;
  title: string;
  uploader?: string | null;
  thumbnail: string | null;
  duration: number | null;
  width: number | null;
  height: number | null;
  heights: number[];
  ext: string | null;
  filesize: number | null;
  extractor: string | null;
  audio_only: boolean;
  live: boolean;
}

export interface VideoProbe {
  url: string;
  final_url: string;
  method: "yt-dlp" | "page" | "browser";
  items: VideoItem[];
  notes: string[];
}

export interface VideoCaps {
  ffmpeg: string | null;
  ffmpeg_error: string | null;
  yt_dlp: string | null;
  playwright: boolean;
  formats: Record<VideoFormat, boolean>;
}

export interface VideoBgOptions {
  format: VideoFormat;
  color?: string;
  smooth?: number;
  max_side?: number;
  fps_cap?: number;
}

export interface UpscaleOptions {
  method: "ai" | "classic";
  model: string | null;
  scale: number | null;
  target: number | null;
  sharpen: number;
  format?: "png" | "jpg" | "webp";
}

export interface UpscaleStatus {
  loaded: boolean;
  models: { file: string; size_mb: number }[];
  problem: string | null;
  model?: string;
  scale?: number;
  provider?: string;
  warning?: string | null;
}