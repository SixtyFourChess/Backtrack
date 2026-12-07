#!/usr/bin/env python3
"""
VidGrab - paste YouTube / Instagram / TikTok links, get video files you can watch offline.

Run:  python vidgrab.py            (opens http://localhost:8765 in your browser)
      python vidgrab.py --lan      (also reachable from your phone on the same Wi-Fi)
"""
import argparse
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

try:
    import yt_dlp
except ImportError:
    print("yt-dlp not found, installing it now...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp", "imageio-ffmpeg"])
    import yt_dlp

OUT_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "VidGrab")
MEDIA_EXT = {".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3", ".opus", ".ogg"}
ANSI = re.compile(r"\x1b\[[0-9;]*m")

JOBS = {}
JOB_ORDER = []
LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=3)


def find_ffmpeg():
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


FFMPEG = find_ffmpeg()


def platform_of(url):
    host = (urlparse(url).hostname or "").lower()
    if "youtube" in host or "youtu.be" in host:
        return "YouTube"
    if "instagram" in host:
        return "Instagram"
    if "tiktok" in host:
        return "TikTok"
    return "Other"


def human_bytes(n):
    if not n:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def clean_error(msg):
    msg = ANSI.sub("", msg).replace("ERROR: ", "").strip()
    low = msg.lower()
    if any(k in low for k in ("login", "cookies", "sign in", "private", "rate-limit", "not available")):
        msg += ("  |  Tip: set 'Use login from' to the browser where you're signed in "
                "to this site, then hit Retry.")
    return msg[:600]


def build_opts(job):
    q = job["quality"]
    tag = "" if q == "best" else (" audio" if q == "audio" else f" {q}p")
    opts = {
        "outtmpl": os.path.join(OUT_DIR, job["platform"], "%(title).120B [%(id)s]" + tag + ".%(ext)s"),
        "windowsfilenames": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "color": {"stdout": "no_color", "stderr": "no_color"},
        "retries": 5,
        "fragment_retries": 5,
        "progress_hooks": [lambda d: on_progress(job, d)],
        "postprocessor_hooks": [lambda d: on_postprocess(job, d)],
    }
    if FFMPEG:
        opts["ffmpeg_location"] = FFMPEG
    if job.get("cookies"):
        opts["cookiesfrombrowser"] = (job["cookies"],)

    if q == "audio":
        opts["format"] = "ba/b"
        if FFMPEG:
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    elif FFMPEG:
        # H.264 + AAC in MP4 plays on basically everything (phones, TVs, QuickTime, Windows).
        opts["format"] = "bv*+ba/b"
        opts["merge_output_format"] = "mp4"
        sort = ["vcodec:h264", "acodec:m4a"]
        if q in ("1080", "720", "480"):
            sort = [f"res:{q}"] + sort
        opts["format_sort"] = sort
    else:
        # No ffmpeg: only single-file formats (no merging possible).
        limit = f"[height<={q}]" if q in ("1080", "720", "480") else ""
        opts["format"] = f"b[ext=mp4]{limit}/b{limit}/b"
    return opts


def on_progress(job, d):
    info = d.get("info_dict") or {}
    if info.get("title") and not job.get("title"):
        job["title"] = info["title"]
    if info.get("thumbnail") and not job.get("thumb"):
        job["thumb"] = info["thumbnail"]
    if d["status"] == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        done = d.get("downloaded_bytes") or 0
        job["progress"] = round(done * 100 / total, 1) if total else None
        speed = d.get("speed")
        eta = d.get("eta")
        parts = []
        if speed:
            parts.append(human_bytes(speed) + "/s")
        if eta is not None:
            parts.append(f"{int(eta)}s left")
        if total:
            parts.append(human_bytes(total))
        job["detail"] = " · ".join(parts)
        job["status"] = "downloading"
    elif d["status"] == "finished":
        job["status"] = "processing"
        job["detail"] = "Finishing up..."


def on_postprocess(job, d):
    if d["status"] == "started":
        job["status"] = "processing"
        job["detail"] = "Converting..." if d.get("postprocessor") == "ExtractAudio" else "Finishing up..."
    if d["status"] == "finished" and d.get("postprocessor") == "MoveFiles":
        fp = (d.get("info_dict") or {}).get("filepath")
        if fp:
            job.setdefault("_paths", []).append(fp)


def rel(path):
    return os.path.relpath(path, OUT_DIR).replace(os.sep, "/")


def run_job(job):
    job.update(status="starting", progress=None, detail="Looking up video...", error=None, files=[])
    job["_paths"] = []
    try:
        with yt_dlp.YoutubeDL(build_opts(job)) as ydl:
            info = ydl.extract_info(job["url"], download=True)
        paths = list(job["_paths"])
        if not paths and info:
            for entry in (info.get("entries") or [info]):
                for rd in (entry or {}).get("requested_downloads") or []:
                    if rd.get("filepath"):
                        paths.append(rd["filepath"])
        files = []
        for p in dict.fromkeys(paths):
            if os.path.exists(p):
                files.append(rel(p))
        if info and not job.get("title"):
            job["title"] = info.get("title")
        if not files:
            raise RuntimeError("Download finished but no file was produced.")
        job.update(status="done", progress=100, detail="", files=files)
    except Exception as e:
        job.update(status="error", error=clean_error(str(e)), detail="")


def add_job(url, quality, cookies):
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "url": url, "quality": quality, "cookies": cookies,
           "platform": platform_of(url), "status": "queued", "title": None, "thumb": None,
           "progress": None, "detail": "Waiting...", "error": None, "files": [], "added": time.time()}
    with LOCK:
        JOBS[jid] = job
        JOB_ORDER.insert(0, jid)
    POOL.submit(run_job, job)
    return jid


def public_job(job):
    return {k: v for k, v in job.items() if not k.startswith("_")}


def library():
    items = []
    if not os.path.isdir(OUT_DIR):
        return items
    for root, _, files in os.walk(OUT_DIR):
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext not in MEDIA_EXT or ".part" in f or f.endswith(".ytdl"):
                continue
            p = os.path.join(root, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            name = re.sub(r"\s*\[[^\]]+\](\s+(audio|\d+p))?$", "", os.path.splitext(f)[0])
            items.append({"path": rel(p), "name": name, "ext": ext[1:], "size": human_bytes(st.st_size),
                          "mtime": st.st_mtime, "platform": os.path.basename(root) if root != OUT_DIR else "",
                          "audio": ext in {".m4a", ".mp3", ".opus", ".ogg"}})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def open_folder(path):
    os.makedirs(path, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class Handler(BaseHTTPRequestHandler):
    server_version = "VidGrab"

    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/jobs":
            with LOCK:
                jobs = [public_job(JOBS[j]) for j in JOB_ORDER]
            self.send_json({"jobs": jobs, "ffmpeg": bool(FFMPEG), "folder": OUT_DIR})
        elif u.path == "/api/library":
            self.send_json({"items": library()})
        elif u.path.startswith("/files/"):
            self.serve_file(unquote(u.path[len("/files/"):]), "dl" in parse_qs(u.query))
        else:
            self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            data = self.read_json()
        except Exception:
            return self.send_json({"error": "bad json"}, 400)
        if u.path == "/api/download":
            urls = [x.strip() for x in data.get("urls", []) if re.match(r"^https?://", x.strip(), re.I)]
            quality = data.get("quality") if data.get("quality") in ("best", "1080", "720", "480", "audio") else "best"
            cookies = data.get("cookies") if data.get("cookies") in ("chrome", "firefox", "edge", "safari", "brave", "opera", "vivaldi") else None
            ids = [add_job(x, quality, cookies) for x in dict.fromkeys(urls)]
            self.send_json({"ids": ids})
        elif u.path == "/api/retry":
            job = JOBS.get(data.get("id"))
            if not job:
                return self.send_json({"error": "not found"}, 404)
            if data.get("cookies") is not None:
                job["cookies"] = data["cookies"] or None
            job.update(status="queued", detail="Waiting...", error=None)
            POOL.submit(run_job, job)
            self.send_json({"ok": True})
        elif u.path == "/api/clear":
            with LOCK:
                for jid in list(JOB_ORDER):
                    if JOBS[jid]["status"] in ("done", "error"):
                        JOB_ORDER.remove(jid)
                        JOBS.pop(jid)
            self.send_json({"ok": True})
        elif u.path == "/api/open":
            if not self.is_local():
                return self.send_json({"error": "only from this computer"}, 403)
            target = OUT_DIR
            if data.get("path"):
                target = os.path.dirname(self.safe_path(data["path"]) or OUT_DIR)
            open_folder(target)
            self.send_json({"ok": True})
        elif u.path == "/api/delete":
            p = self.safe_path(data.get("path", ""))
            if not p or not os.path.isfile(p):
                return self.send_json({"error": "not found"}, 404)
            os.remove(p)
            self.send_json({"ok": True})
        else:
            self.send_error(404)

    def safe_path(self, relpath):
        p = os.path.realpath(os.path.join(OUT_DIR, relpath))
        root = os.path.realpath(OUT_DIR)
        return p if p.startswith(root + os.sep) else None

    def serve_file(self, relpath, attachment):
        p = self.safe_path(relpath)
        if not p or not os.path.isfile(p):
            return self.send_error(404)
        size = os.path.getsize(p)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m and (m.group(1) or m.group(2)):
            s, e = m.groups()
            if s:
                start, end = int(s), (int(e) if e else size - 1)
            else:
                start = max(0, size - int(e))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if attachment:
            from urllib.parse import quote
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(os.path.basename(p))}")
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def main():
    global OUT_DIR
    ap = argparse.ArgumentParser(description="VidGrab")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--lan", action="store_true", help="allow phones/tablets on your Wi-Fi to use it")
    ap.add_argument("--folder", help=f"where to save videos (default {OUT_DIR})")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    if args.folder:
        OUT_DIR = os.path.abspath(os.path.expanduser(args.folder))
    os.makedirs(OUT_DIR, exist_ok=True)

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    server = None
    for port in range(args.port, args.port + 20):
        try:
            server = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError:
            continue
    if not server:
        sys.exit("Couldn't find a free port.")
    port = server.server_address[1]
    url = f"http://localhost:{port}"
    print("\n  VidGrab is running")
    print(f"  Open:   {url}")
    if args.lan and lan_ip():
        print(f"  Phone:  http://{lan_ip()}:{port}   (same Wi-Fi)")
    print(f"  Saving: {OUT_DIR}")
    print(f"  ffmpeg: {FFMPEG or 'NOT FOUND (lower quality, no MP3)'}")
    print(f"  yt-dlp: {yt_dlp.version.__version__}")
    print("\n  Close this window (or Ctrl+C) to quit.\n")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Bye.")


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VidGrab</title>
<style>
:root{--bg:#0d0e11;--panel:#16181d;--panel2:#1c1f25;--line:#272a32;--text:#eceef2;--mute:#8d929c;--acc:#ff4d5e;--ok:#3ecf8e;--err:#ff7070;--warn:#f5b84b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:880px;margin:0 auto;padding:34px 18px 90px}
header{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:22px}
h1{font-size:24px;margin:0;letter-spacing:-.02em}
h1 b{color:var(--acc)}
.sub{color:var(--mute);font-size:14px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--mute);margin:30px 0 10px;display:flex;justify-content:space-between;align-items:center}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px}
textarea{width:100%;min-height:104px;resize:vertical;background:#0a0b0d;color:var(--text);border:1px solid var(--line);border-radius:10px;padding:12px 14px;font:14px/1.5 ui-monospace,Menlo,Consolas,monospace}
textarea:focus,select:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 3px #ff4d5e22}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-top:12px}
label{color:var(--mute);font-size:12px;display:flex;flex-direction:column;gap:5px}
select{background:#0a0b0d;color:var(--text);border:1px solid var(--line);border-radius:9px;padding:9px 10px;font:inherit;font-size:14px}
button{font:inherit;cursor:pointer;border-radius:9px;border:1px solid var(--line);background:var(--panel2);color:var(--text);padding:7px 12px;font-size:13px}
button:hover{border-color:#3a3e48}
button.primary{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600;font-size:15px;padding:10px 22px;margin-left:auto}
button.primary:hover{filter:brightness(1.08)}
button.link{background:none;border:0;color:var(--mute);padding:0;font-size:12px;text-transform:none;letter-spacing:0}
button.link:hover{color:var(--text)}
.hint{color:var(--mute);font-size:12px;margin-top:10px}
.warn{background:#3a2c10;border:1px solid #6b5220;color:var(--warn);border-radius:10px;padding:10px 12px;font-size:13px;margin-bottom:14px;display:none}
.list{display:flex;flex-direction:column;gap:8px}
.item{display:flex;gap:12px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:10px}
.thumb{width:96px;height:54px;border-radius:7px;background:#000 center/cover no-repeat;flex:none;display:flex;align-items:center;justify-content:center;color:#555;font-size:20px}
.meta{flex:1;min-width:0}
.title{font-weight:550;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.line2{color:var(--mute);font-size:12px;margin-top:2px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.badge{font-size:11px;font-weight:600;padding:1px 7px;border-radius:99px;background:#2a2d35;color:#c9ccd3}
.badge.YouTube{background:#3a1416;color:#ff8a8a}.badge.Instagram{background:#35153a;color:#f39bf0}.badge.TikTok{background:#103236;color:#6ff0e6}
.bar{height:5px;background:#0a0b0d;border-radius:9px;overflow:hidden;margin-top:7px}
.bar i{display:block;height:100%;background:var(--acc);width:0;transition:width .4s}
.bar.indet i{width:35%;animation:slide 1.1s infinite ease-in-out}
@keyframes slide{0%{margin-left:-35%}100%{margin-left:100%}}
.err{color:var(--err);font-size:12px;margin-top:4px;word-break:break-word}
.ok{color:var(--ok)}
.acts{display:flex;gap:6px;flex:none}
.empty{color:var(--mute);font-size:14px;padding:18px;text-align:center;border:1px dashed var(--line);border-radius:12px}
.modal{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;padding:20px;z-index:9}
.modal.on{display:flex}
.modal video{max-width:100%;max-height:85vh;border-radius:10px;background:#000}
.modal audio{width:min(520px,90vw)}
.modal .x{position:absolute;top:14px;right:16px;font-size:18px}
.toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:#2a2d35;padding:9px 16px;border-radius:9px;font-size:14px;opacity:0;transition:opacity .25s;pointer-events:none}
.toast.on{opacity:1}
@media (max-width:560px){.thumb{width:64px;height:40px}.item{flex-wrap:wrap}.acts{width:100%;justify-content:flex-end}button.primary{width:100%;margin-left:0}}
</style></head><body>
<div class="wrap">
  <header>
    <h1>Vid<b>Grab</b></h1>
    <div class="sub">YouTube · Instagram · TikTok → files on your computer</div>
  </header>

  <div class="warn" id="nofff">ffmpeg wasn't found, so YouTube downloads are capped at lower quality and "Audio only" saves M4A instead of MP3. Run the launcher script again to fix it.</div>

  <div class="card">
    <textarea id="urls" placeholder="Paste one or more links, one per line&#10;https://www.youtube.com/watch?v=...&#10;https://www.instagram.com/reel/...&#10;https://www.tiktok.com/@user/video/..."></textarea>
    <div class="row">
      <label>Quality
        <select id="q">
          <option value="best">Best (MP4)</option>
          <option value="1080">1080p (MP4)</option>
          <option value="720">720p (MP4, smaller)</option>
          <option value="480">480p (MP4, tiny)</option>
          <option value="audio">Audio only (MP3)</option>
        </select>
      </label>
      <label>Use login from
        <select id="ck">
          <option value="">Nothing (public videos)</option>
          <option value="chrome">Chrome</option>
          <option value="firefox">Firefox</option>
          <option value="edge">Edge</option>
          <option value="safari">Safari</option>
          <option value="brave">Brave</option>
          <option value="opera">Opera</option>
          <option value="vivaldi">Vivaldi</option>
        </select>
      </label>
      <button class="primary" id="go">Download</button>
    </div>
    <div class="hint">Ctrl/⌘ + Enter also works. Instagram often needs "Use login from" set to a browser where you're signed in.</div>
  </div>

  <h2><span>Downloads</span><button class="link" id="clear">Clear finished</button></h2>
  <div class="list" id="jobs"><div class="empty">Nothing yet. Paste a link above.</div></div>

  <h2><span>Your library</span><button class="link" id="openf">Open folder</button></h2>
  <div class="list" id="lib"></div>
</div>

<div class="modal" id="modal"><button class="x" id="closeM">✕</button><div id="player"></div></div>
<div class="toast" id="toast"></div>

<script>
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fileUrl = (p, dl) => "/files/" + p.split("/").map(encodeURIComponent).join("/") + (dl ? "?dl=1" : "");
const isLocal = ["localhost","127.0.0.1","[::1]"].includes(location.hostname);
let timer = null, doneSeen = new Set();

function toast(msg){ const t=$("#toast"); t.textContent=msg; t.classList.add("on"); clearTimeout(t._h); t._h=setTimeout(()=>t.classList.remove("on"),2200); }
async function api(path, body){
  const r = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {});
  if(!r.ok) throw new Error((await r.text()) || r.status);
  return r.json();
}
try { $("#q").value = localStorage.vgQ || "best"; $("#ck").value = localStorage.vgCk || ""; } catch(e){}
$("#q").onchange = () => { try{localStorage.vgQ=$("#q").value}catch(e){} };
$("#ck").onchange = () => { try{localStorage.vgCk=$("#ck").value}catch(e){} };

async function submit(){
  const urls = $("#urls").value.split(/\s+/).map(s=>s.trim()).filter(s=>/^https?:\/\//i.test(s));
  if(!urls.length){ toast("Paste at least one link"); return; }
  await api("/api/download", {urls, quality:$("#q").value, cookies:$("#ck").value});
  $("#urls").value = "";
  toast(urls.length === 1 ? "Added" : `Added ${urls.length} links`);
  poll();
}
$("#go").onclick = submit;
$("#urls").addEventListener("keydown", e => { if(e.key==="Enter" && (e.ctrlKey||e.metaKey)) submit(); });
$("#clear").onclick = async () => { await api("/api/clear", {}); poll(); };
$("#openf").onclick = async () => { if(!isLocal){ toast("Only works on the computer running VidGrab"); return; } await api("/api/open", {}); };

function play(path, audio){
  const src = fileUrl(path);
  $("#player").innerHTML = audio ? `<audio controls autoplay src="${src}"></audio>` : `<video controls autoplay playsinline src="${src}"></video>`;
  $("#modal").classList.add("on");
}
function closeModal(){ $("#modal").classList.remove("on"); $("#player").innerHTML=""; }
$("#closeM").onclick = closeModal;
$("#modal").onclick = e => { if(e.target.id==="modal") closeModal(); };
document.addEventListener("keydown", e => { if(e.key==="Escape") closeModal(); });

function jobHTML(j){
  const name = esc(j.title || j.url);
  const thumb = j.thumb ? `style="background-image:url('${esc(j.thumb)}')"` : "";
  let status = "", bar = "", acts = "";
  if(j.status === "done"){
    status = `<span class="ok">✓ Saved</span>`;
    const f = j.files[0], audio = /\.(mp3|m4a|opus|ogg)$/i.test(f||"");
    if(f) acts = `<button onclick='play(${JSON.stringify(f)},${audio})'>▶ Play</button><a href="${fileUrl(f,1)}"><button>Save</button></a>`;
    if(j.files.length > 1) status += ` · ${j.files.length} files`;
  } else if(j.status === "error"){
    status = `<span style="color:var(--err)">Failed</span>`;
    acts = `<button onclick='retry(${JSON.stringify(j.id)})'>Retry</button>`;
  } else {
    status = esc(j.status === "queued" ? "Queued" : j.detail || "Working...");
    const ind = j.progress == null || j.status !== "downloading";
    bar = `<div class="bar ${ind ? "indet" : ""}"><i style="width:${ind ? "" : j.progress + "%"}"></i></div>`;
    if(!ind) status = `${j.progress.toFixed(0)}% · ` + status;
  }
  return `<div class="item"><div class="thumb" ${thumb}>${j.thumb ? "" : "▶"}</div>
    <div class="meta"><div class="title" title="${name}">${name}</div>
      <div class="line2"><span class="badge ${esc(j.platform)}">${esc(j.platform)}</span><span>${status}</span></div>
      ${bar}${j.error ? `<div class="err">${esc(j.error)}</div>` : ""}</div>
    <div class="acts">${acts}</div></div>`;
}
async function retry(id){ await api("/api/retry", {id, cookies:$("#ck").value}); poll(); }

async function loadLib(){
  const {items} = await api("/api/library");
  $("#lib").innerHTML = items.length ? items.map(it => `
    <div class="item"><div class="thumb">${it.audio ? "♪" : "▶"}</div>
      <div class="meta"><div class="title" title="${esc(it.name)}">${esc(it.name)}</div>
        <div class="line2">${it.platform ? `<span class="badge ${esc(it.platform)}">${esc(it.platform)}</span>` : ""}<span>${esc(it.ext.toUpperCase())} · ${esc(it.size)} · ${new Date(it.mtime*1000).toLocaleDateString()}</span></div></div>
      <div class="acts"><button onclick='play(${JSON.stringify(it.path)},${it.audio})'>▶ Play</button>
        <a href="${fileUrl(it.path,1)}"><button>Save</button></a>
        <button onclick='del(${JSON.stringify(it.path)})' title="Delete">🗑</button></div></div>`).join("")
    : `<div class="empty">Downloaded videos show up here.</div>`;
}
async function del(path){ if(!confirm("Delete this file?")) return; await api("/api/delete", {path}); loadLib(); }

async function poll(){
  clearTimeout(timer);
  try{
    const d = await api("/api/jobs");
    $("#nofff").style.display = d.ffmpeg ? "none" : "block";
    $("#jobs").innerHTML = d.jobs.length ? d.jobs.map(jobHTML).join("") : `<div class="empty">Nothing yet. Paste a link above.</div>`;
    let fresh = false;
    for(const j of d.jobs) if(j.status==="done" && !doneSeen.has(j.id)){ doneSeen.add(j.id); fresh = true; }
    if(fresh) loadLib();
    const busy = d.jobs.some(j => !["done","error"].includes(j.status));
    timer = setTimeout(poll, busy ? 700 : 4000);
  }catch(e){ timer = setTimeout(poll, 3000); }
}
poll(); loadLib();
</script>
</body></html>
"""

if __name__ == "__main__":
    main()
