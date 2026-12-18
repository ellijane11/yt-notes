"""Finds the moments in a video worth a screenshot.

The whole video is sampled once a second at a small size. From those samples:

  1. each second gets a score for how much it looks like a drawing, slide, code
     or board (strong lines on flat areas) and not like a person talking
  2. the video is cut into stretches that show one picture. A diagram is often
     built up bit by bit, so within a stretch the fullest, stillest second wins
  3. near-identical pictures are merged, and the best ones are saved full size
"""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

W, H = 320, 180
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _samples(video):
    """Yields one small RGB picture per second of video."""
    cmd = ["ffmpeg", "-v", "error", "-skip_frame", "noref", "-i", str(video), "-an", "-sn",
           "-vf", f"fps=1:round=zero:start_time=0,scale={W}:{H}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    size = W * H * 3
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def _measure(rgb):
    """(score, ink): how diagram-like a picture is, and how much is drawn on it."""
    a = rgb.astype(np.int16)
    g = (a[..., 0] * 77 + a[..., 1] * 150 + a[..., 2] * 29) >> 8
    gx = np.abs(np.diff(g, axis=1))[:-1, :]
    gy = np.abs(np.diff(g, axis=0))[:, :-1]
    grad = np.maximum(gx, gy)
    ink = float((grad > 34).mean())
    flat = float((grad < 4).mean())

    # share of the picture covered by its four commonest colours
    q = (rgb[::2, ::2] >> 5).astype(np.int32)
    counts = np.bincount((q[..., 0] << 6 | q[..., 1] << 3 | q[..., 2]).ravel(), minlength=512)
    palette = float(np.sort(counts)[-4:].sum() / counts.sum())

    r, gg, b = a[..., 0], a[..., 1], a[..., 2]
    skin = float(((r > 95) & (gg > 40) & (b > 20) & (r - np.minimum(gg, b) > 15)
                  & (r - gg > 12) & (r > b) & (r - gg < 90)).mean())

    detail = min(ink / 0.05, 1.0) if ink < 0.22 else max(0.2, 1 - (ink - 0.22) * 3)
    score = detail * (0.55 * flat + 0.45 * palette) * (1 - min(skin * 1.4, 0.7))
    return score, ink


def _changed(a, b):
    """Share of the picture that differs between two grey samples."""
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)) > 22).mean())


def find(video, duration, progress=lambda f: None, cancelled=lambda: False, limit=None):
    """Returns [{'t': second, 'score': 0..1}] in time order."""
    grey, score, ink = [], [], []
    for i, rgb in enumerate(_samples(video)):
        s, k = _measure(rgb)
        score.append(s)
        ink.append(k)
        grey.append(rgb[..., 1].copy())
        if i % 15 == 0:
            if cancelled():
                return []
            progress(min(i / max(duration, 1), 1))
    n = len(grey)
    if not n:
        return []

    step = [1.0] + [_changed(grey[i - 1], grey[i]) for i in range(1, n)] + [1.0]
    motion = [max(step[i], step[i + 1]) for i in range(n)]

    # People move all the time; boards, slides and diagrams hold still. This is
    # what separates a lecturer in front of a blackboard from the blackboard.
    for i in range(n):
        near = sorted(step[max(i - 2, 1):i + 3])
        busy = near[len(near) // 2] if near else 0
        score[i] *= 1 - min(busy * 5, 0.8)

    # cut into stretches that show one picture
    stretches, start, ref = [], 0, 0
    for i in range(1, n):
        drift = _changed(grey[ref], grey[i])
        # thin lines on a plain ground change few pixels, so a drawing that has
        # been changing slowly for a while also counts as a new picture
        if step[i] > 0.16 or drift > 0.24 or (i - start >= 25 and drift > max(.02, .45 * ink[i])):
            stretches.append((start, i))
            start = ref = i
        elif i - start == 3:
            ref = i   # let a fade-in settle before using it as the reference
    stretches.append((start, n))

    picks = []
    for a, b in stretches:
        best, best_v = a, -9.0
        for i in range(a, b):
            late = (i - a) / max(b - a, 1)
            v = score[i] + min(ink[i], .2) * 1.5 + 0.06 * late - min(motion[i], .5) * 0.9
            if v > best_v:
                best, best_v = i, v
        # a stretch that passes in a flash is a transition, not a picture
        if b - a >= 2 or motion[best] < .05:
            picks.append(best)

    # merge repeats: keep whichever copy has more drawn on it
    kept = []
    for i in picks:
        twin = next((k for k in reversed(kept[-14:]) if _changed(grey[k], grey[i]) < min(.035, max(.008, .3 * ink[i]))), None)
        if twin is None:
            kept.append(i)
        elif ink[i] > ink[twin] * 1.04:
            kept[kept.index(twin)] = i
    kept = sorted(set(kept))

    good = [i for i in kept if score[i] >= 0.35]
    if len(good) >= 8:
        kept = good   # enough real visuals, so leave the talking heads out
    limit = limit or int(min(90, max(24, duration / 60 * 5)))
    while len(kept) > limit:
        # drop the weakest, judged a little more kindly when nothing else is near
        def worth(j):
            lo = kept[j - 1] if j else kept[j] - 60
            hi = kept[j + 1] if j + 1 < len(kept) else kept[j] + 60
            return score[kept[j]] + min((hi - lo) / 240, 0.25)
        kept.pop(min(range(len(kept)), key=worth))
    return [{"t": int(i), "score": round(float(score[i]), 3)} for i in kept]


def grab(source, t, out, width=1280):
    """Saves one full-size picture. `source` is a file or a direct video address."""
    out = Path(out)
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(t, 0):.2f}", "-i", str(source), "-frames:v", "1",
           "-vf", f"scale='min({width},iw)':-2", "-q:v", "3", str(out)]
    r = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=NO_WINDOW)
    if r.returncode or not out.exists() or out.stat().st_size < 500:
        raise RuntimeError(r.stderr.decode("utf8", "replace").strip()[-300:] or "No picture at that moment.")
    return out


def moment(t):
    """A sample stands for the end of its second, so that is where to look."""
    return t + 0.9


def save_all(video, frames, folder):
    """Saves every candidate; returns the ones that worked."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    def one(f):
        try:
            grab(video, moment(f["t"]), folder / f"f{f['t']}.jpg")
            return f
        except (RuntimeError, subprocess.TimeoutExpired):
            return None
    with ThreadPoolExecutor(4) as pool:
        return [f for f in pool.map(one, frames) if f]
