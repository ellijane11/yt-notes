"""Video notes: paste a YouTube link, get study notes with screenshots.

Run start.bat, or: python app.py   then open http://localhost:8477
"""
import hmac
import io
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
import webbrowser
import zipfile
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

import frames
import writer
import youtube
from writer import WriterError, clock
from youtube import VideoError

HERE = Path(__file__).resolve().parent
LIBRARY = Path(os.environ.get("YT_NOTES_LIBRARY") or HERE / "library")
HOME = Path(os.environ.get("YT_NOTES_HOME") or Path.home() / ".yt-notes")   # settings and temporary files
PORT = int(os.environ.get("YT_NOTES_PORT") or 8477)
LIBRARY.mkdir(parents=True, exist_ok=True)
HOME.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
jobs, lock = {}, threading.Lock()


class Cancelled(Exception):
    pass


# ---------- files

def read(path, default=None):
    try:
        return json.loads(Path(path).read_text("utf8"))
    except (OSError, ValueError):
        return default


def write(path, data):
    tmp = Path(f"{path}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf8")
    for attempt in range(6):
        try:
            return os.replace(tmp, path)
        except PermissionError:   # OneDrive holds a file for a moment while it syncs
            time.sleep(.15 * (attempt + 1))
    os.replace(tmp, path)


def settings():
    return read(HOME / "settings.json", {})


def folder(vid):
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        raise VideoError("No such video.")
    return LIBRARY / vid


# ---------- making notes

STEPS = ["Video", "Words", "Pictures", "Notes"]


def work(job):
    vid, opt = job["video"], job["options"]
    tmp = HOME / "tmp" / job["id"]

    def say(step):
        def report(message, part):
            if job["cancel"]:
                raise Cancelled
            job["step"] = step
            if message:
                job["message"] = message
            if part is not None and (message or part):
                job["part"] = round(part, 3)
        return report

    try:
        tmp.mkdir(parents=True, exist_ok=True)
        home = folder(vid)
        source = read(home / "source.json")
        if not source or opt.get("fresh"):
            say(0)("Finding the video", 0)
            info = youtube.details(vid)
            video = {"id": vid, "title": info.get("title") or "Untitled", "channel": info.get("channel") or info.get("uploader") or "",
                     "duration": int(info.get("duration") or 0), "date": info.get("upload_date") or "",
                     "chapters": [{"t": int(c["start_time"]), "title": c["title"]} for c in info.get("chapters") or []]}
            job["title"] = video["title"]
            say(1)("Getting the captions", 0)
            lines, lang, auto = youtube.captions(info)
            if not lines:
                lines, lang = youtube.listen(vid, tmp, say(1))
                auto = True
            path = youtube.download(vid, tmp, youtube.VIDEO, "video", say(2), "Downloading the picture")
            say(2)("Looking for diagrams, slides and board writing", 0)
            found = frames.find(path, video["duration"], lambda f: say(2)("Looking for diagrams, slides and board writing", f),
                                lambda: job["cancel"])
            say(2)(f"Saving {len(found)} pictures", .98)
            found = frames.save_all(path, found, home / "frames")
            source = {"video": video, "lines": lines, "lang": lang, "auto": auto,
                      "frames": [{"id": f"f{f['t']}", "t": f["t"], "score": f["score"]} for f in found]}
            say(2)(None, 0)
            write(home / "source.json", source)
        job["title"] = source["video"]["title"]

        ctx = {**source, "folder": home / "frames", "detail": opt["detail"], "focus": opt["focus"],
               "language": opt["language"] or "English"}
        say(3)("Starting the notes", 0)
        notes, made = writer.ENGINES[opt["engine"]](ctx, settings(), say(3))
        say(3)("Saving", 1)
        save_note(vid, notes, made, opt)
        job["state"] = "done"
    except Cancelled:
        job["state"] = "cancelled"
    except (VideoError, WriterError) as e:
        job.update(state="failed", message=str(e))
    except Exception as e:   # anything unforeseen still has to reach the page
        app.logger.exception("job failed")
        job.update(state="failed", message=f"Something went wrong: {type(e).__name__}: {e}"[:300])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        home = LIBRARY / vid
        if job["state"] != "done" and home.exists() and not (home / "source.json").exists():
            shutil.rmtree(home, ignore_errors=True)


def save_note(vid, notes, made, opt):
    home = folder(vid)
    old = read(home / "note.json")
    if old:
        write(home / "note.previous.json", old)
    for s in notes["sections"]:
        s["id"] = uuid.uuid4().hex[:8]
    write(home / "note.json", {**notes, **made, "created": int(time.time()), "detail": opt["detail"], "focus": opt["focus"]})


# ---------- keeping other websites out: this server only answers its own page,
# or, while sharing (share.bat), visitors who know the password

# The tunnel connects to its own port, and everything arriving there needs the password.
SHARE_PORT = PORT + 1
SHARE_PASSWORD = None


@app.before_request
def guard():
    if request.environ.get("SERVER_PORT") == str(SHARE_PORT):
        if request.path == "/alive":   # lets the fixed link on GitHub Pages see that sharing is on
            return jsonify(ok=True), 200, {"Access-Control-Allow-Origin": "*"}
        given = request.authorization.password if request.authorization else ""
        if not SHARE_PASSWORD or not hmac.compare_digest(given.encode(), SHARE_PASSWORD.encode()):
            return "Enter the password shown in the share window.", 401, {"WWW-Authenticate": 'Basic realm="Video notes"'}
    elif request.host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
        return "Not here.", 403
    if request.method != "GET" and not request.is_json:
        return jsonify(error="Send JSON."), 415


@app.errorhandler(VideoError)
@app.errorhandler(WriterError)
def plain_error(e):
    return jsonify(error=str(e)), 400


@app.after_request
def fresh(r):
    if not request.path.startswith("/media/"):
        r.headers["Cache-Control"] = "no-store"
    return r


# ---------- pages and data

@app.get("/")
def home_page():
    return send_from_directory(HERE / "static", "index.html")


@app.get("/media/<vid>/<name>")
def media(vid, name):
    if not re.fullmatch(r"[fg]\d+\.jpg", name):
        return "", 404
    return send_from_directory(folder(vid) / "frames", name, max_age=86400)


@app.get("/api/library")
def library():
    out = []
    for p in LIBRARY.iterdir():
        s = read(p / "source.json") if p.is_dir() else None
        if not s:
            continue
        n = read(p / "note.json")
        figs = [f["frame"] for x in (n or {}).get("sections", []) for f in x["figures"]]
        best = max(s["frames"], key=lambda f: f["score"], default=None)
        out.append({"id": p.name, "title": (n or {}).get("title") or s["video"]["title"], "channel": s["video"]["channel"],
                    "duration": s["video"]["duration"], "created": (n or {}).get("created", 0), "ready": bool(n),
                    "engine": (n or {}).get("engine"), "figures": len(figs), "cover": figs[:3] or ([best["id"]] if best else [])})
    return jsonify(sorted(out, key=lambda x: -x["created"]))


@app.get("/api/note/<vid>")
def note(vid):
    s = read(folder(vid) / "source.json")
    if not s:
        return jsonify(error="These notes aren't in your library."), 404
    return jsonify(video=s["video"], frames=sorted(s["frames"], key=lambda f: f["t"]), lines=s["lines"],
                   note=read(folder(vid) / "note.json"), previous=(folder(vid) / "note.previous.json").exists())


@app.put("/api/note/<vid>")
def save(vid):
    home = folder(vid)
    s, old, new = read(home / "source.json"), read(home / "note.json"), request.get_json()
    if not s or not old:
        return jsonify(error="These notes aren't in your library."), 404
    if not isinstance(new, dict):
        return jsonify(error="That isn't a note."), 400
    ctx = {"frames": s["frames"], "video": s["video"]}
    raw = {**new, "sections": [{**x, "start": clock(x.get("start") or 0)} for x in new.get("sections") or [] if isinstance(x, dict)]}
    clean = writer.tidy(raw, ctx)
    for x in clean["sections"]:
        x["id"] = uuid.uuid4().hex[:8]
    merged = {**old, **clean, "edited": int(time.time())}
    write(home / "note.json", merged)
    return jsonify(merged)


@app.post("/api/note/<vid>/restore")
def restore(vid):
    home = folder(vid)
    now, before = read(home / "note.json"), read(home / "note.previous.json")
    if not before:
        return jsonify(error="There is no earlier version."), 404
    write(home / "note.json", before)
    write(home / "note.previous.json", now)
    return jsonify(ok=True)


@app.delete("/api/note/<vid>")
def delete(vid):
    home = folder(vid)
    if any(j["video"] == vid and j["state"] == "running" for j in jobs.values()):
        return jsonify(error="These notes are being written right now."), 409
    if (home / "source.json").exists():
        shutil.rmtree(home)
    return jsonify(ok=True)


@app.post("/api/note/<vid>/shot")
def shot(vid):
    """A screenshot of any moment, taken straight from YouTube."""
    home = folder(vid)
    s = read(home / "source.json")
    if not s:
        return jsonify(error="These notes aren't in your library."), 404
    try:
        t = min(max(float(request.get_json().get("t")), 0), max(s["video"]["duration"] - .2, 0))
    except (TypeError, ValueError, AttributeError):
        return jsonify(error="Which moment?"), 400
    fid = f"g{round(t * 10)}"
    if not any(f["id"] == fid for f in s["frames"]):
        try:
            frames.grab(youtube.stream_url(vid), t, home / "frames" / f"{fid}.jpg")
        except Exception as e:
            if isinstance(e, VideoError):
                raise
            raise VideoError("YouTube didn't hand over that moment. Try again, or pick one a second away.") from None
        with lock:
            s = read(home / "source.json")
            s["frames"].append({"id": fid, "t": round(t, 1), "score": 1})
            write(home / "source.json", s)
    return jsonify(next(f for f in s["frames"] if f["id"] == fid))


# ---------- jobs

@app.post("/api/jobs")
def start():
    d = request.get_json()
    vid = youtube.video_id(d.get("link"))
    engine = d.get("engine")
    if engine not in writer.ENGINES:
        return jsonify(error="Choose how the notes should be written."), 400
    cfg = settings()
    if engine == "claude" and not writer.claude_ready(cfg) or engine == "groq" and not cfg.get("groq_key"):
        return jsonify(error=f"{engine.title()} isn't connected yet.", need=engine), 400
    with lock:
        running = next((j for j in jobs.values() if j["state"] == "running"), None)
        if running:
            if running["video"] == vid:
                return jsonify(id=running["id"])
            return jsonify(error="Another video is being worked on. Wait for it or cancel it first."), 409
        job = {"id": uuid.uuid4().hex[:10], "video": vid, "state": "running", "step": 0, "part": 0, "message": "Starting",
               "title": "", "cancel": False, "began": time.time(),
               "options": {"engine": engine, "detail": "standard" if d.get("detail") == "standard" else "deep",
                           "focus": str(d.get("focus") or "")[:500], "language": str(d.get("language") or "")[:40],
                           "fresh": bool(d.get("fresh"))}}
        jobs[job["id"]] = job
    threading.Thread(target=work, args=(job,), daemon=True).start()
    return jsonify(id=job["id"])


def public(j):
    return {**{k: j[k] for k in ("id", "video", "state", "step", "part", "message", "title")}, "seconds": round(time.time() - j["began"])}


@app.get("/api/jobs")
def running():
    return jsonify([public(j) for j in jobs.values() if j["state"] == "running"])


@app.get("/api/jobs/<jid>")
def progress(jid):
    return jsonify(public(jobs[jid])) if jid in jobs else (jsonify(error="That job is gone."), 404)


@app.post("/api/jobs/<jid>/cancel")
def cancel(jid):
    if jid in jobs:
        jobs[jid]["cancel"] = True
    return jsonify(ok=True)


# ---------- settings: keys are kept in your user folder and never sent back to the page

def shown():
    c = settings()
    return {"claude": writer.claude_ready(c), "claudeKey": bool(c.get("claude_key")), "groq": bool(c.get("groq_key")),
            "groqModel": c.get("groq_model", ""), "library": str(LIBRARY)}


@app.get("/api/settings")
def get_settings():
    return jsonify(shown())


@app.post("/api/settings")
def set_settings():
    c, d = settings(), request.get_json()
    for k in ("claude_key", "groq_key", "groq_model"):
        if k in d:
            c[k] = str(d[k] or "").strip()
            if not c[k]:
                del c[k]
    write(HOME / "settings.json", c)
    return jsonify(shown())


# ---------- taking notes elsewhere

def markdown(vid, video, n, link):
    url = youtube.watch_url(vid)

    def stamps(text):
        def one(m):
            t = writer.seconds(m.group(1))
            return f"[{m.group(1)}]({url}&t={t}s)" if t is not None and t <= video["duration"] else m.group(0)
        return re.sub(r"\[(\d{1,2}(?::\d{2}){1,2})\](?!\()", one, text)

    at = {f["id"]: f["t"] for f in read(folder(vid) / "source.json")["frames"]}
    out = ["---", f"title: {json.dumps(n['title'], ensure_ascii=False)}", f"source: {url}",
           f"channel: {json.dumps(video['channel'], ensure_ascii=False)}", f"created: {time.strftime('%Y-%m-%d', time.localtime(n['created']))}",
           "---", "", f"# {n['title']}", ""]
    if n["one_line"]:
        out += [f"> {n['one_line']}", ""]
    for s in n["sections"]:
        out += [f"## {s['heading']}", "", f"[{clock(s['start'])}]({url}&t={int(s['start'])}s)" + (f" · *{s['cue']}*" if s["cue"] else ""), ""]
        out += [stamps(s["body"]), ""]
        for f in s["figures"]:
            cap = f["caption"].replace("\n", " ")
            out += [f"![Screenshot at {clock(at[f['frame']])}]({link(f['frame'])})", ""] + ([f"*{stamps(cap)}*", ""] if cap else [])
    if n["summary"]:
        out += ["## Summary", "", stamps(n["summary"]), ""]
    if n["takeaways"]:
        out += ["## Remember", ""] + [f"- {t}" for t in n["takeaways"]] + [""]
    if n["terms"]:
        out += ["## Terms", ""] + [f"- **{t['term']}**: {t['meaning']}" for t in n["terms"]] + [""]
    if n["questions"]:
        out += ["## Test yourself", ""]
        for i, q in enumerate(n["questions"], 1):
            out += [f"{i}. {q['question']}", f"   - {q['answer']}"]
    return "\n".join(out).rstrip() + "\n"


@app.get("/api/note/<vid>/markdown.zip")
def export(vid):
    home = folder(vid)
    s, n = read(home / "source.json"), read(home / "note.json")
    if not s or not n:
        return jsonify(error="These notes aren't in your library."), 404
    name = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", n["title"])).strip()[:80] or vid
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{name}/{name}.md", markdown(vid, s["video"], n, lambda f: f"images/{f}.jpg"))
        for x in n["sections"]:
            for f in x["figures"]:
                p = home / "frames" / f"{f['frame']}.jpg"
                if p.exists():
                    z.write(p, f"{name}/images/{f['frame']}.jpg")
    buf.seek(0)
    return send_file(buf, "application/zip", as_attachment=True, download_name=f"{name}.zip")


# ---------- sharing: a public link through Cloudflare's free tunnel, behind a password

CLOUDFLARED = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


def share():
    global SHARE_PASSWORD
    import secrets
    import subprocess
    import urllib.request
    c = settings()
    if not c.get("share_password"):
        c["share_password"] = "-".join(secrets.token_hex(3) for _ in range(3))
        write(HOME / "settings.json", c)
    SHARE_PASSWORD = c["share_password"]

    tool = shutil.which("cloudflared") or HOME / "cloudflared.exe"
    if not Path(tool).exists():
        print("First share: downloading Cloudflare's tunnel program (about 60 MB)...")
        urllib.request.urlretrieve(CLOUDFLARED, f"{tool}.part")
        os.replace(f"{tool}.part", tool)

    from werkzeug.serving import make_server
    threading.Thread(target=make_server("127.0.0.1", SHARE_PORT, app, threaded=True).serve_forever, daemon=True).start()
    tunnel = subprocess.Popen([str(tool), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{SHARE_PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def watch():
        shown = False
        for line in tunnel.stderr:
            found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if found and not shown:
                shown = True
                link = found.group(0)
                fixed = publish_link(link)
                print(f"\nLink:         {fixed or link}\n" + (f"Today's link: {link}\n" if fixed else "") +
                      f"Password:     {SHARE_PASSWORD}  (any username)\n"
                      "The link works while this window is open.\n")
        print("The tunnel stopped. Close this window and run share.bat again.")

    threading.Thread(target=watch, daemon=True).start()
    import atexit
    atexit.register(tunnel.terminate)


def publish_link(link):
    """Puts today's tunnel link in the GitHub repo's website field, where the fixed
    GitHub Pages link (docs/index.html) looks it up. Returns the fixed link, or None."""
    import subprocess
    try:
        remote = subprocess.run(["git", "remote", "get-url", "origin"], cwd=HERE, capture_output=True, text=True).stdout
        owner, repo = re.search(r"github\.com[:/]([^/]+)/([^/.\s]+)", remote).groups()
        subprocess.run(["gh", "repo", "edit", f"{owner}/{repo}", "--homepage", link], check=True, capture_output=True,
                       timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"https://{owner.lower()}.github.io/{repo}/"
    except Exception:
        return None   # no git, no GitHub CLI or not signed in: today's link still works


def keep_downloader_fresh():
    """YouTube changes often and old downloaders stop working, so update it weekly."""
    mark = HOME / "updated"
    if mark.exists() and time.time() - mark.stat().st_mtime < 7 * 86400:
        return
    import subprocess
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "--disable-pip-version-check", "yt-dlp[default]"],
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode == 0:
        mark.touch()


if __name__ == "__main__":
    shutil.rmtree(HOME / "tmp", ignore_errors=True)
    threading.Thread(target=keep_downloader_fresh, daemon=True).start()
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is missing. Install it with:  winget install Gyan.FFmpeg")
    url = f"http://localhost:{PORT}"
    import socket
    with socket.socket() as probe:
        busy = probe.connect_ex(("127.0.0.1", PORT)) == 0
    if "--share" in sys.argv:
        if busy:
            sys.exit("Video notes is already running. Close that window first, then run share.bat.")
        share()
    if "--no-browser" not in sys.argv:
        threading.Timer(0 if busy else 1, webbrowser.open, (url,)).start()
    if busy:
        print(f"Already running at {url}")
        time.sleep(1)
    else:
        print(f"Video notes is running at {url}\nClose this window to stop it.")
        import logging
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        app.run("127.0.0.1", PORT, threaded=True)
