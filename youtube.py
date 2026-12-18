"""Everything that talks to YouTube: video details, captions, the video file."""
import json
import re
import time

import yt_dlp

ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/|^)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")


class VideoError(Exception):
    """A problem worth showing to the person in plain words."""


class _Quiet:
    def debug(self, m): pass
    info = warning = error = debug


def video_id(link):
    link = (link or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{11}$", link) and not re.search(r"youtube\.com|youtu\.be|youtube-nocookie\.com", link):
        raise VideoError("That doesn't look like a YouTube link.")
    m = ID.search(link)
    if not m:
        raise VideoError("I couldn't find a video in that link. Open the video and copy its address.")
    return m.group(1)


def watch_url(vid):
    return f"https://www.youtube.com/watch?v={vid}"


def _ydl(**extra):
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
                             "logger": _Quiet(), "js_runtimes": {"node": {}, "deno": {}}, "retries": 10, "fragment_retries": 10, "socket_timeout": 30, "continuedl": True, **extra})


def _plain(e):
    s = re.sub(r"\x1b\[[0-9;]*m|^ERROR:\s*(\[\w+\]\s*)?([\w-]{11}:\s*)?", "", str(e)).strip()
    if "Private video" in s:
        return "That video is private."
    if "confirm your age" in s:
        return "That video is age-restricted, so it can't be opened without signing in."
    if "not a bot" in s:
        return "YouTube is asking this computer to prove it isn't a robot. Wait a while and try again."
    if "getaddrinfo" in s or "Failed to resolve" in s:
        return "YouTube couldn't be reached. Check your internet connection."
    return s.split(". Use --")[0][:300] or "YouTube didn't return this video."


def details(vid):
    try:
        with _ydl() as y:
            info = y.extract_info(watch_url(vid), download=False)
    except yt_dlp.utils.DownloadError as e:
        raise VideoError(_plain(e)) from None
    if info.get("live_status") in ("is_live", "is_upcoming"):
        raise VideoError("That video is live or hasn't started. Try again once it has ended.")
    return info


# ---------- captions

def _choose(info):
    """Picks the caption track in the language spoken; people's own captions win."""
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    spoken = next((k[:-5] for k in auto if k.endswith("-orig")), None) or info.get("language") or "en"
    short = spoken.split("-")[0]
    for k in [spoken, short] + sorted(manual):
        if k in manual and k.split("-")[0] == short:
            return manual[k], k, False
    for k in (spoken + "-orig", spoken, short):
        if k in auto:
            return auto[k], k, True
    if manual:
        k = "en" if "en" in manual else sorted(manual)[0]
        return manual[k], k, False
    return None, None, None


def _lines(events):
    """Joins caption fragments into lines of about a sentence or two."""
    out, t0, words = [], None, ""
    for e in events:
        text = "".join(s.get("utf8", "") for s in e.get("segs") or []).replace("\n", " ").strip()
        if not text or e.get("aAppend"):
            continue
        t = e.get("tStartMs", 0) / 1000
        if t0 is None:
            t0 = t
        words = f"{words} {text}".strip()
        span = t + e.get("dDurationMs", 0) / 1000 - t0
        if (span > 8 and re.search(r"[.?!][\"')\]]*$", words)) or span > 16:
            out.append({"t": round(t0, 1), "text": re.sub(r"\s+", " ", words)})
            t0, words = None, ""
    if words:
        out.append({"t": round(t0, 1), "text": re.sub(r"\s+", " ", words)})
    return out


def captions(info):
    """(lines, language, made_by_machine), or (None, None, None) if there are none."""
    track, lang, auto = _choose(info)
    if not track:
        return None, None, None
    url = next((f["url"] for f in track if f.get("ext") == "json3"), None)
    if not url:
        return None, None, None
    for attempt in range(4):
        try:
            with _ydl() as y:
                data = json.loads(y.urlopen(url).read().decode("utf8"))
            lines = _lines(data.get("events") or [])
            return (lines, lang, auto) if lines else (None, None, None)
        except Exception:   # YouTube briefly refuses captions when asked too often
            time.sleep(2 * (attempt + 1))
    return None, None, None


def listen(vid, folder, report):
    """No captions: write them on this computer with faster-whisper."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise VideoError("This video has no captions, and the speech-to-text add-on isn't installed. "
                         "Run this, then try again: %USERPROFILE%\\.yt-notes\\venv\\Scripts\\pip install faster-whisper") from None
    report("No captions, so downloading the sound", 0)
    path = download(vid, folder, "ba[ext=m4a]/ba", "audio", report)
    report("Listening to the video and writing out the words", 0)
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segs, meta = model.transcribe(str(path), vad_filter=True)
    events = []
    for s in segs:
        report("Listening to the video and writing out the words", s.end / max(meta.duration, 1))
        events.append({"tStartMs": s.start * 1000, "dDurationMs": (s.end - s.start) * 1000, "segs": [{"utf8": s.text}]})
    lines = _lines(events)
    if not lines:
        raise VideoError("Nobody speaks in this video, so there is nothing to take notes from.")
    return lines, meta.language


# ---------- the picture

VIDEO = "bv*[height<=720][vcodec^=avc1]/bv*[height<=720]/b[height<=720]/bv*/b"


def download(vid, folder, fmt, name, report=lambda m, f: None, label="Downloading the sound"):
    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d.get("status") == "downloading" and total:
            report(label, min(d.get("downloaded_bytes", 0) / total, 1))
    for attempt in range(4):
        try:
            # a dropped connection carries on from where it stopped
            with _ydl(format=fmt, outtmpl=str(folder / f"{name}.%(ext)s"), progress_hooks=[hook]) as y:
                info = y.extract_info(watch_url(vid), download=True)
                return folder / f"{name}.{info['ext']}"
        except yt_dlp.utils.DownloadError as e:
            message = _plain(e)
            if attempt == 3 or "internet" not in message and "timed out" not in str(e):
                raise VideoError(message) from None
            report("Connection dropped, trying again", None)
            time.sleep(5 * (attempt + 1))


def stream_url(vid):
    """A direct address ffmpeg can jump around in, for one-off screenshots."""
    try:
        with _ydl(format="bv*[height<=720][vcodec^=avc1][protocol^=http]/b[protocol^=http]/bv*[height<=720]") as y:
            return y.extract_info(watch_url(vid), download=False)["url"]
    except yt_dlp.utils.DownloadError as e:
        raise VideoError(_plain(e)) from None
