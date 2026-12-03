# ImageForge Studio

A local-first image workspace: find the highest-resolution image on a web page, download the original, remove the background with BRIA RMBG-2.0 on your own GPU, and keep everything in a searchable library.

Runs entirely on your PC at `http://127.0.0.1:8000`. No Docker, no cloud AI.

## Quick start (Windows 10/11)

You need: **Python 3.12** (python.org, tick "Add python.exe to PATH"), internet for the first start, and for GPU speed an NVIDIA driver from the last two years. Nothing else (no CUDA toolkit, no ffmpeg install).

1. Right-click the zip, **Extract All...**, for example to `E:\ImageForge`.
2. Double-click **`START_HERE.bat`**. The first start creates the environment and installs everything (about 5-15 minutes, a few GB because the GPU libraries come with it). Later starts take seconds.
3. Read the health check it prints:
   - `[OK]` lines are fine. `[WARN]` lines tell you the exact fix. `[FAIL]` stops the app until fixed.
4. Put the BRIA model in `models\` as `models\bria-rmbg-2.0.onnx` (get the ONNX file from the briaai/RMBG-2.0 page on Hugging Face; free account, accept BRIA's terms). A model already in `%USERPROFILE%\.u2net` is found automatically.
5. Your browser opens `http://127.0.0.1:8000`. Keep the black window open while you work; close it to stop.

Helpers: `CHECK_GPU.bat` (is the GPU really used?), `VIDEO_TEST.bat` (tests the video pipeline), `REPAIR.bat` (reinstalls packages if something breaks), `DEEP_SCAN_SETUP.bat` (optional browser engine for hard-to-scan video pages).

## What is in the app

| Page | What it does |
|---|---|
| Dashboard | Quick actions, GPU and model status, storage, recent images, failed-job alerts |
| Image Extractor | Single/multi URL input, `.txt` import, URL validation and duplicate detection, candidate gallery with real measured sizes, ranking explanation, compare two candidates, one image per page, Quick and Selection modes |
| Background Remover | Drag and drop or pick from library, before/after slider with checkerboard, zoom and pan, side-by-side, single and batch, retry failed, export PNG or ZIP |
| Videos | Paste page links and download the video (YouTube, X, TikTok, Vimeo, Reddit, news sites, direct files, HLS/DASH streams and ~1,800 more via yt-dlp; page scan and optional browser "Deep scan" for everything else), library with player, **background removal for video** (transparent WebM, ProRes 4444, solid-color MP4 or mask video; audio kept), side-by-side preview, import your own clips |
| Asset Library | Grid/list, search, filters (type, width, status, tag, project), sorting, tags, reprocess, batch export, confirmed delete |
| Projects | Create, rename, delete (confirmed), per-project URLs and assets, export |
| Job Queue | Live progress over Server-Sent Events, retry, cancel, errors per item, open output folder, clear history |
| Settings | 9 categories, all editable in the UI |

## Videos

**Find and download:** open *Videos*, paste one or more links and press *Find videos*. The app tries, in order: (1) yt-dlp (about 1,800 sites plus direct `.mp4` / `.webm` / `.m3u8` / `.mpd` links), (2) a scan of the page itself (`<video>` tags, `og:video`, structured data, links and URLs hidden in scripts, embedded players), (3) optionally a hidden browser that plays the page and records the media it loads (*Deep scan*; run `DEEP_SCAN_SETUP.bat` once to install it). Pick the quality (up to 4K) and download. Several links and playlists work at once.

**Remove the background from a video:** select a video, choose an output and press *Remove background* (or tick it before downloading). Every frame goes through the same RMBG model on your GPU; the mask is smoothed over time to reduce flicker, then the video is re-encoded with the original audio.

| Output | Use it for |
|---|---|
| Transparent WebM (VP9 alpha) | Web pages, OBS, DaVinci Resolve, most editors; previews in the app |
| Transparent ProRes 4444 `.mov` | Premiere, After Effects, Final Cut (big files; cannot be previewed in a browser) |
| MP4 on a solid color | Chroma green, white, any color; plays everywhere |
| Black and white mask MP4 | A luma matte for compositing in an editor |

Speed: the *Processing size limit* and *Frame rate limit* settings (Settings > Video) trade quality for speed. Only one job uses the GPU at a time.

**Good to know**
- DRM-protected streams (Netflix, Disney+, Prime Video, most paid services) are not downloadable and the app does not try to bypass DRM or paywalls.
- For members-only videos you can already watch, set *Use my browser's sign-in cookies* in Settings > Video (Firefox is the most reliable).
- Only download and edit videos you have the right to use.
- Sites change often. If one stops working, press *Update downloader* on the Videos page and restart the app.
- Videos are stored in `data\videos\originals` and `data\videos\processed`.

## How it works

```
React + TypeScript (Vite)  --REST + SSE-->  FastAPI  --> SQLite (data/app.db) + files (data/)
                                              |-- image_discovery  + site_adapters/ (generic, Pinterest, Shopify,
                                              |                      WordPress, Amazon, Wikimedia, X/Twitter media)
                                              |-- resolution_selector (measure, score, de-duplicate)
                                              |-- downloader / asset_manager
                                              |-- background_removal (model loaded once, reused)
                                              `-- job_manager (persistent; 1 GPU worker, 2 network workers)
```

### Speed and memory choices

- **Candidates are measured from the first 256 KB** of each image (parallel), not fully downloaded. Only the one you pick is downloaded in full, and small files read completely during the probe are cached and never fetched twice.
- **The model is loaded once** (with a warm-up pass) and kept for all jobs. CUDA uses `cudnn_conv_algo_search=HEURISTIC` so the first image is not slowed by exhaustive tuning.
- **Large images** are matted on a copy limited to 2048 px and the mask is scaled back up, so output colors and dimensions stay full resolution while memory stays small (`Settings > Background Removal`).
- Thumbnails are generated once (JPEG draft mode makes this very fast) and the gallery lazy-loads them.
- Inference is sequential on a single worker; scanning and downloading run on separate workers so the UI never waits on the GPU.

### Reliability

- Original files are stored byte-for-byte and never modified; re-processing never re-downloads.
- A job is only `completed` when every item succeeded. A job with some failures is shown as "completed with N errors" with per-item reasons and a retry that only redoes the failed items. A job where everything failed is `failed`.
- Jobs and the queue persist; after a crash or restart, interrupted jobs show as failed and can be retried, queued jobs resume.
- Output PNGs are validated (RGBA, original size) before they replace anything.

### Security and privacy

- The server binds to `127.0.0.1` and rejects unexpected `Host` headers (DNS rebinding) and cross-site write requests.
- URLs are validated: only `http(s)`, no credentials, and addresses that resolve to private, loopback or link-local networks are blocked unless you enable it in Settings > Privacy. Every redirect hop is re-checked.
- Page size, image size and read timeouts are limited; all file access stays inside `data\`.
- It does not bypass logins, paywalls or anti-bot protection. Some sites only expose thumbnails; the UI says so rather than pretending.

## Folder layout

```
backend\app\{api,services,site_adapters}   FastAPI app
backend\tests                              end-to-end tests (pytest)
frontend\src                               React app (frontend\dist = built UI)
data\{originals,processed,videos,thumbnails,cache,exports}, app.db
models\  logs\  scripts\
```

## Adding a website adapter

Create a class in `backend/app/services/site_adapters/specific.py`:

```python
class MySiteAdapter(SiteAdapter):
    name = "mysite"
    def matches_page(self, url): ...        # page-level discovery rules
    def matches_image(self, url): ...       # image URL -> likely larger variants
    def upgrade(self, url): return [...]
```

then append it to `SPECIFIC` in `site_adapters/__init__.py`. Every guessed variant is verified by a real download before it can be ranked.

## Troubleshooting

**"CUDA was available but ONNX Runtime fell back to the CPU"**: update your NVIDIA driver, install "Microsoft Visual C++ Redistributable 2015-2022 (x64)", then run `REPAIR.bat` (it reinstalls the GPU engine with its own CUDA libraries) and `CHECK_GPU.bat`.

**"No BRIA ONNX model found"**: put the `.onnx` file in `models\`, or set its path in Settings > AI Models. To use a rembg model instead, set Engine to `rembg` (`pip install rembg`).

**A page returns no good image**: the site may need JavaScript. `pip install playwright` and `playwright install chromium`, then set Settings > Extraction > Render JavaScript pages to `fallback`.

**Video: "ffmpeg was not found" or "yt-dlp is not installed"**: close the app and run `START_HERE.bat` again; it installs the video components automatically.

**Video: "Deep scan needs Playwright"**: run `DEEP_SCAN_SETUP.bat` once.

**Different port**: set `IMAGEFORGE_PORT` in the command window before `START_HERE.bat` (for example `set IMAGEFORGE_PORT=8001`). Other overrides: `IMAGEFORGE_DATA`, `IMAGEFORGE_MODELS`.

## Development

`scripts\dev.bat` runs the backend with auto-reload plus the Vite dev server on `:5173`.
Tests: `cd backend && ..\venv\Scripts\python -m pytest tests` (needs `pip install pytest httpx onnx`).

## License note

BRIA RMBG-2.0 is licensed for non-commercial use unless you hold a commercial agreement with BRIA. Check the current terms before commercial use. ImageForge itself contains no BRIA weights.
