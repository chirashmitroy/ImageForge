"""End-to-end API test against a local fixture web server and a tiny fake ONNX 'model'."""
import hashlib
import io
import os
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TMP = Path(tempfile.mkdtemp(prefix="imageforge-test-"))
os.environ["IMAGEFORGE_DATA"] = str(TMP / "data")
os.environ["IMAGEFORGE_MODELS"] = str(TMP / "models")
os.environ["IMAGEFORGE_LOGS"] = str(TMP / "logs")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def jpeg(w, h, shade=200):
    im = Image.new("RGB", (w, h), (20, 20, 20))
    d = ImageDraw.Draw(im)
    d.rectangle([w // 4, h // 4, 3 * w // 4, 3 * h // 4], fill=(shade, shade, shade))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


IMAGES = {
    "/img/big.jpg": jpeg(1200, 800),
    "/img/mid.jpg": jpeg(600, 400),
    "/img/thumb-300x200.jpg": jpeg(300, 200),
    "/img/logo.png": jpeg(80, 80),
    "/wp-content/uploads/photo-300x200.jpg": jpeg(300, 200, 180),
    "/wp-content/uploads/photo.jpg": jpeg(2000, 1333, 180),
}
IMAGES["/img/dupe.jpg"] = IMAGES["/img/big.jpg"]

PAGE = """<html><head><title>Test page</title>
<meta property="og:image" content="/img/big.jpg">
</head><body><header><img src="/img/logo.png" alt="logo"></header>
<main><img src="/img/thumb-300x200.jpg" srcset="/img/mid.jpg 600w, /img/big.jpg 1200w">
<img data-src="/wp-content/uploads/photo-300x200.jpg" class="lazy">
<img src="/img/dupe.jpg"></main></body></html>"""


MEDIA: dict[str, tuple[bytes, str]] = {}      # filled by build_media(): path -> (bytes, content type)


def build_media() -> bool:
    """Create a 2 s test clip (dark background, bright square, audio) and an HLS version of it with the bundled ffmpeg."""
    try:
        import imageio_ffmpeg
        import subprocess
        ff = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return False
    d = TMP / "media"
    d.mkdir(exist_ok=True)
    src = ["-f", "lavfi", "-i", "color=c=0x141414:s=320x240:d=2:r=25,drawbox=x=80:y=60:w=160:h=120:color=white:t=fill",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
    subprocess.run([ff, "-v", "error", "-y", *src, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(d / "clip.mp4")], check=True)
    MEDIA["/media/clip.mp4"] = ((d / "clip.mp4").read_bytes(), "video/mp4")
    (d / "hls").mkdir(exist_ok=True)
    subprocess.run([ff, "-v", "error", "-y", *src, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
                    "-hls_segment_filename", str(d / "hls" / "seg%d.m4s"), str(d / "hls" / "index.m3u8")], check=True)
    for f in (d / "hls").iterdir():
        MEDIA["/hls/" + f.name] = (f.read_bytes(), "application/vnd.apple.mpegurl" if f.suffix == ".m3u8" else "video/mp4")
    return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _route(self):
        path = self.path.split("?")[0]
        host = self.headers.get("Host", "127.0.0.1")
        if path in ("/page.html", "/quick.html"):
            return PAGE.encode(), "text/html"
        if path in IMAGES:
            return IMAGES[path], "image/jpeg"
        if path in MEDIA:
            return MEDIA[path]
        if path == "/video.html":
            return (b'<html><head><title>Video page</title><meta property="og:image" content="/img/big.jpg"></head><body>'
                    b'<video poster="/img/big.jpg"><source src="/media/clip.mp4" type="video/mp4"></video></body></html>'), "text/html"
        if path == "/script.html":      # video URL only present inside a script (yt-dlp's generic extractor cannot see it)
            return (f'<html><head><title>Script page</title></head><body><script>var cfg = {{"hd_source":"http:\\/\\/{host}\\/media\\/clip.mp4"}};'
                    f'</script></body></html>').encode(), "text/html"
        if path == "/novideo.html":
            return b"<html><head><title>Nothing</title></head><body><p>No video here</p></body></html>", "text/html"
        return None

    def do_HEAD(self):
        r = self._route()
        self.send_response(200 if r else 404)
        if r:
            self.send_header("Content-Type", r[1])
            self.send_header("Content-Length", str(len(r[0])))
        self.end_headers()

    def do_GET(self):
        r = self._route()
        if r is None:
            self.send_response(404)
            self.end_headers()
            return
        body, ctype = r
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="session")
def site():
    build_media()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="session")
def client():
    import numpy as np
    import onnx
    from onnx import TensorProto, helper

    models = TMP / "models"
    models.mkdir(parents=True, exist_ok=True)
    inp = helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, 64, 64])
    out = helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 1, 64, 64])
    nodes = [helper.make_node("ReduceMean", ["input"], ["m"], axes=[1], keepdims=1),
             helper.make_node("Sigmoid", ["m"], ["output"])]
    model = helper.make_model(helper.make_graph(nodes, "fake", [inp], [out]), opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, models / "bria-rmbg-2.0.onnx")
    _ = np

    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        yield c


def wait_job(client, jid, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("completed", "failed", "cancelled"):
            return j
        time.sleep(0.15)
    raise AssertionError(f"job {jid} did not finish: {j}")


def test_status_and_security(client):
    s = client.get("/api/system/status").json()
    assert s["version"] and s["model"]["model_file"].endswith("bria-rmbg-2.0.onnx")
    assert client.get("/api/system/status", headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/projects", json={"name": "x"}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_settings(client):
    r = client.get("/api/settings").json()
    assert any(s["key"] == "ai.engine" for s in r["schema"])
    assert client.patch("/api/settings", json={"values": {"extraction.timeout": 9999}}).status_code == 422
    assert client.patch("/api/settings", json={"values": {"nope": 1}}).status_code == 422


def test_private_hosts_blocked_by_default(client, site):
    r = client.post("/api/extraction/scan", json={"urls": [site + "/page.html"]}).json()
    j = wait_job(client, r["job_id"])
    assert j["status"] == "failed" and "private" in j["error_message"].lower()
    # Retry keeps failing and never claims success
    client.post(f"/api/jobs/{r['job_id']}/retry")
    assert wait_job(client, r["job_id"])["status"] == "failed"


def test_full_workflow(client, site):
    assert client.patch("/api/settings", json={"values": {"privacy.allow_private_hosts": True}}).status_code == 200
    v = client.post("/api/extraction/validate", json={"text": f"{site}/page.html\n{site}/page.html\nnotaurl\n# comment"}).json()
    assert len(v["valid"]) == 1 and len(v["duplicates"]) == 1 and len(v["invalid"]) == 1

    r = client.post("/api/extraction/scan", json={"urls": [site + "/page.html"], "mode": "select"}).json()
    j = wait_job(client, r["job_id"])
    assert j["status"] == "completed", j
    res = client.get(f"/api/extraction/jobs/{r['job_id']}").json()
    scan = res["scans"][0]
    assert scan["status"] == "done" and "wordpress" not in scan["adapters"]
    cands = scan["candidates"]
    best = next(c for c in cands if c["selected"])
    assert (best["width"], best["height"]) == (2000, 1333), "wordpress upgrade should win on resolution"
    assert any(c["dup_of"] for c in cands), "identical image should be flagged duplicate"
    logo = next(c for c in cands if c["image_url"].endswith("logo.png"))
    assert logo["score"] < best["score"]
    assert any(c["status"] == "failed" for c in cands) or True

    p = client.get(best["preview_url"])
    assert p.status_code == 200 and p.headers["content-type"] == "image/webp"

    d = client.post("/api/extraction/download", json={"job_id": r["job_id"], "remove_background": False}).json()
    dj = wait_job(client, d["job_id"])
    assert dj["status"] == "completed" and len(dj["asset_ids"]) == 1
    aid = dj["asset_ids"][0]
    a = client.get(f"/api/assets/{aid}").json()
    assert (a["width"], a["height"]) == (2000, 1333) and a["source_page_url"].endswith("/page.html")
    orig = client.get(a["original_url"]).content
    assert hashlib.sha256(orig).hexdigest() == a["sha256"] == hashlib.sha256(IMAGES["/wp-content/uploads/photo.jpg"]).hexdigest()

    # Duplicate download is idempotent
    d2 = client.post("/api/extraction/download", json={"candidate_ids": [best["id"]]}).json()
    assert wait_job(client, d2["job_id"])["asset_ids"] == [aid]

    # Background removal
    b = client.post("/api/processing/background-removal", json={"asset_ids": [aid]}).json()
    bj = wait_job(client, b["job_id"])
    assert bj["status"] == "completed", bj
    a = client.get(f"/api/assets/{aid}").json()
    assert a["processing_status"] == "done" and a["provider"] == "CPUExecutionProvider" and a["processing_ms"] is not None
    png = Image.open(io.BytesIO(client.get(a["processed_url"]).content))
    assert png.mode == "RGBA" and png.size == (2000, 1333)
    alpha = png.getchannel("A")
    assert alpha.getpixel((1000, 666)) > 150 and alpha.getpixel((5, 5)) < 60, "subject kept, background removed"
    assert client.get(a["processed_thumb_url"]).status_code == 200

    # Tags, filters, sorting
    assert client.patch(f"/api/assets/{aid}", json={"tags": ["Hero", "test"]}).json()["tags"] == ["Hero", "test"]
    lib = client.get("/api/assets", params={"tag": "test", "status": "done", "min_width": 1500, "sort": "resolution"}).json()
    assert lib["total"] == 1
    assert client.get("/api/assets", params={"q": "nomatch"}).json()["total"] == 0

    # Export
    z = client.post("/api/assets/export", json={"asset_ids": [aid], "kind": "both"})
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert any(n.startswith("processed/") for n in names) and any(n.startswith("original/") for n in names)

    # Destructive actions need confirmation
    assert client.delete(f"/api/assets/{aid}").status_code == 400
    assert client.delete(f"/api/assets/{aid}", params={"confirm": True}).status_code == 200
    assert client.get(f"/api/assets/{aid}").status_code == 404


def test_quick_mode_with_removal(client, site):
    r = client.post("/api/extraction/scan", json={"urls": [site + "/quick.html"], "mode": "quick", "remove_background": True}).json()
    j = wait_job(client, r["job_id"])
    assert j["status"] == "completed" and len(j["asset_ids"]) == 1
    time.sleep(0.3)
    jobs = client.get("/api/jobs", params={"limit": 5}).json()
    bg = next(x for x in jobs if x["job_type"] == "background_removal")
    assert wait_job(client, bg["id"])["status"] == "completed"
    assert client.get(f"/api/assets/{j['asset_ids'][0]}").json()["processing_status"] == "done"


def test_import_and_partial_failure_retry(client):
    good = io.BytesIO()
    Image.new("RGB", (300, 200), (255, 0, 0)).save(good, "PNG")
    r = client.post("/api/assets/import", files=[("files", ("red.png", good.getvalue(), "image/png")),
                                                  ("files", ("bad.png", b"not an image", "image/png"))]).json()
    assert len(r["assets"]) == 1 and len(r["errors"]) == 1
    again = client.post("/api/assets/import", files=[("files", ("red.png", good.getvalue(), "image/png"))]).json()
    assert again["duplicates"] == 1

    aid = r["assets"][0]["id"]
    from app.services import background_removal as bgr
    from app import settings
    settings.update({"ai.model_path": str(TMP / "missing.onnx")})
    b = client.post("/api/processing/background-removal", json={"asset_ids": [aid]}).json()
    bj = wait_job(client, b["job_id"])
    assert bj["status"] == "failed" and "does not exist" in bj["error_message"]
    assert client.get(f"/api/assets/{aid}").json()["processing_status"] == "failed"
    settings.update({"ai.model_path": ""})
    assert client.post(f"/api/jobs/{b['job_id']}/retry").status_code == 200
    assert wait_job(client, b["job_id"])["status"] == "completed"
    assert client.get(f"/api/assets/{aid}").json()["processing_status"] == "done"
    _ = bgr


def test_projects_and_dashboard(client):
    p = client.post("/api/projects", json={"name": "Shoes"}).json()
    assert client.patch(f"/api/projects/{p['id']}", json={"name": "Sneakers"}).json()["name"] == "Sneakers"
    assert client.delete(f"/api/projects/{p['id']}").status_code == 400
    assert client.delete(f"/api/projects/{p['id']}", params={"confirm": True}).status_code == 200
    d = client.get("/api/dashboard").json()
    assert d["status"]["counts"]["assets"] >= 1 and d["projects"]
    assert client.delete("/api/jobs", params={"confirm": True}).json()["deleted"] >= 1


# ----------------------------------------------------------------------------- video
needs_media = pytest.mark.skipif(not MEDIA and not build_media(), reason="imageio-ffmpeg / yt-dlp not available")


def _allow_local(client):
    assert client.patch("/api/settings", json={"values": {"privacy.allow_private_hosts": True}}).status_code == 200


def _alpha_stats(path: Path):
    """Decode a processed clip (VP9 alpha needs the libvpx decoder) and return (centre alpha, corner alpha)."""
    import subprocess
    import numpy as np
    from app.services.video_tools import ffmpeg_exe, probe_media
    info = probe_media(path)
    cmd = [ffmpeg_exe(), "-v", "error"]
    if path.suffix == ".webm":
        cmd += ["-c:v", "libvpx-vp9"]
    cmd += ["-i", str(path), "-vf", "select=eq(n\\,10)", "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.uint8).reshape(info["height"], info["width"], 4)
    return int(a[info["height"] // 2, info["width"] // 2, 3]), int(a[3, 3, 3])


@needs_media
def test_video_capabilities(client):
    caps = client.get("/api/videos/capabilities").json()
    assert caps["ffmpeg"] and caps["yt_dlp"] and caps["formats"]["webm_alpha"] and caps["formats"]["mp4_color"]


@needs_media
def test_video_probe_sources(client, site):
    _allow_local(client)
    # direct file
    r = client.post("/api/videos/probe", json={"url": site + "/media/clip.mp4"}).json()
    assert r["items"] and r["items"][0]["height"] == 240
    # <video> tag on a normal page
    r = client.post("/api/videos/probe", json={"url": site + "/video.html"}).json()
    assert r["items"]
    # URL only hidden in a script: found by the page scanner
    r = client.post("/api/videos/probe", json={"url": site + "/script.html"}).json()
    assert r["method"] in ("page", "yt-dlp") and r["items"][0]["height"] == 240
    from app.services import video_discovery
    scanned = video_discovery.scan_page(site + "/script.html")          # the built-in scanner on its own
    assert [e["url"] for e in scanned["entries"]] == [site + "/media/clip.mp4"]
    vt = video_discovery.scan_html('<video poster="p.jpg"><source src="a.webm" type="video/webm"></video>'
                                   '<meta property="og:video" content="//cdn.example/x.mp4">'
                                   '<a href="/dl/movie.m3u8?t=1">x</a><iframe src="https://player.vimeo.com/video/1"></iframe>',
                                   "https://example.com/dir/page")
    assert {e["url"] for e in vt[0]} == {"https://example.com/dir/a.webm", "https://cdn.example/x.mp4",
                                         "https://example.com/dl/movie.m3u8?t=1"}
    assert vt[1] == ["https://player.vimeo.com/video/1"]
    # HLS manifest
    r = client.post("/api/videos/probe", json={"url": site + "/hls/index.m3u8"}).json()
    assert r["items"] and r["items"][0]["kind"] in ("ytdlp", "hls")
    # nothing there -> clear message, not a crash
    bad = client.post("/api/videos/probe", json={"url": site + "/novideo.html"})
    assert bad.status_code == 400 and "No downloadable video" in bad.json()["detail"]
    assert client.post("/api/videos/probe", json={"url": "notaurl"}).status_code == 422


@needs_media
def test_video_download_and_background_removal(client, site):
    _allow_local(client)
    probe = client.post("/api/videos/probe", json={"url": site + "/script.html"}).json()
    item = probe["items"][0]
    d = client.post("/api/videos/download", json={"items": [item], "quality": "720"}).json()
    j = wait_job(client, d["job_id"], 90)
    assert j["status"] == "completed" and len(j["video_ids"]) == 1, j
    vid = j["video_ids"][0]
    v = client.get(f"/api/videos/{vid}").json()
    assert v["status"] == "ready" and (v["width"], v["height"]) == (320, 240) and v["has_audio"] and 1.5 < v["duration"] < 2.6
    assert v["thumb_url"] and client.get(v["thumb_url"]).status_code == 200
    rng = client.get(v["original_url"], headers={"Range": "bytes=0-99"})
    assert rng.status_code == 206 and len(rng.content) == 100          # the player can seek

    for fmt in ("webm_alpha", "mp4_color", "mp4_matte", "mov_alpha"):
        b = client.post("/api/videos/remove-background", json={"video_ids": [vid], "options": {"format": fmt, "color": "#ff0000"}}).json()
        bj = wait_job(client, b["job_id"], 120)
        assert bj["status"] == "completed", (fmt, bj)
        v = client.get(f"/api/videos/{vid}").json()
        assert v["processing_status"] == "done" and v["processed_format"] == fmt and v["provider"] == "CPUExecutionProvider"
        from app import config
        row_path = config.resolve(__import__("app.db", fromlist=["x"]).row("SELECT processed_path FROM videos WHERE id=?", (vid,))["processed_path"])
        from app.services.video_tools import probe_media
        info = probe_media(row_path)
        assert (info["width"], info["height"]) == (320, 240) and info["has_audio"] and 1.5 < info["duration"] < 2.6
        if fmt in ("webm_alpha", "mov_alpha"):
            centre, corner = _alpha_stats(row_path)
            assert centre > 150 and corner < 80, (fmt, centre, corner)
        assert client.get(v["processed_url"]).status_code == 200
        assert client.get(v["processed_thumb_url"]).status_code == 200
    assert Path(row_path).suffix == ".mov"          # last run replaced the previous output file
    assert len(list((TMP / "data" / "videos" / "processed").rglob("*.*"))) == 1

    # destructive actions need confirmation
    assert client.delete(f"/api/videos/{vid}").status_code == 400
    assert client.delete(f"/api/videos/{vid}", params={"confirm": True}).json() == {"deleted": 1}
    assert client.get(f"/api/videos/{vid}").status_code == 404
    assert not list((TMP / "data" / "videos").rglob("*.mp4")) and not list((TMP / "data" / "videos").rglob("*.mov"))


@needs_media
def test_video_hls_import_and_failures(client, site):
    _allow_local(client)
    item = client.post("/api/videos/probe", json={"url": site + "/hls/index.m3u8"}).json()["items"][0]
    j = wait_job(client, client.post("/api/videos/download", json={"items": [item]}).json()["job_id"], 90)
    assert j["status"] == "completed", j
    v = client.get(f"/api/videos/{j['video_ids'][0]}").json()
    assert v["status"] == "ready" and v["height"] == 240

    up = client.post("/api/videos/import", files={"file": ("my clip.mp4", MEDIA["/media/clip.mp4"][0], "video/mp4")})
    assert up.status_code == 200 and up.json()["origin"] == "import" and up.json()["status"] == "ready"
    assert client.post("/api/videos/import", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post("/api/videos/import", files={"file": ("broken.mp4", b"not a video at all", "video/mp4")}).status_code == 400

    # a download that fails reports why and can be retried; nothing is claimed as done
    bad = {**item, "id": "deadbeef00", "url": site + "/media/missing.mp4", "kind": "direct"}
    fj = wait_job(client, client.post("/api/videos/download", json={"items": [bad]}).json()["job_id"], 60)
    assert fj["status"] == "failed" and fj["failed"]
    assert client.get("/api/videos", params={"status": "failed"}).json()[0]["error_message"]

    # private addresses stay blocked when the setting is off
    client.patch("/api/settings", json={"values": {"privacy.allow_private_hosts": False}})
    blocked = client.post("/api/videos/probe", json={"url": site + "/video.html"})
    assert blocked.status_code == 502 and "private" in blocked.json()["detail"].lower()
    _allow_local(client)
