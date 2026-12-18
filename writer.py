"""Turns a transcript and the candidate screenshots into notes.

Three ways to do it:
  claude  sees the transcript and the pictures, and decides which pictures matter
  groq    reads the transcript only; pictures are offered to it by time
  plain   no AI: the transcript under chapter headings, with the clearest pictures
"""
import base64
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

CLAUDE_MODEL = "claude-opus-5-5"
PRICE = {"in": 4.0, "out": 20.0, "cache_write": 5.0, "cache_read": 0.2}   # dollars per million tokens
GROQ = "https://api.groq.com/openai/v1"
GROQ_PREFER = ("openai/gpt-oss-120b", "llama-3.3-70b-versatile", "openai/gpt-oss-20b", "llama-3.1-8b-instant")


class WriterError(Exception):
    pass


def clock(s):
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def seconds(text):
    try:
        n = 0
        for part in str(text).strip("[] ").split(":"):
            n = n * 60 + int(float(part))
        return n
    except ValueError:
        return None


# ---------- what is asked for

RULES = """You write study notes from a YouTube video for someone who will study from the notes and may never rewatch the video.

What good notes do here:
- Teach the content itself. Write "A neuron holds a number between 0 and 1", not "The speaker explains what a neuron is".
- Keep what makes the ideas usable: definitions, the reasoning and the steps between claims, worked examples with their actual numbers, formulas with every symbol explained, code, caveats, common mistakes the video warns about.
- Follow the video's order, one section per idea. Leave out greetings, sponsors, channel promotion and jokes.
- Use only what the video says or shows. If you add a clarification of your own, mark it "(Added: ...)". If the captions are garbled, use the sense that fits and the spelling of real terms.
- Use plain, direct sentences, in the language asked for.

Format of each section's body, in Markdown:
- Short paragraphs for explanations, bullets for lists of facts, numbered lists for steps, tables for comparisons, fenced blocks for code. Sub-headings start at ###.
- **Bold** a term only where it is first defined.
- Math in LaTeX between $...$ or $$...$$.
- Put a timestamp such as [12:34] after a key claim or example so the reader can jump there. Use times from the transcript.
- Don't repeat the section heading, and don't mention screenshots by their id in the body.

The cue for each section is one short question the section answers; the reader covers the notes and tests themselves with it."""

PICTURES = """Screenshots: candidate frames appear in the transcript at the moment they were on screen, each with an id such as f221.
- Attach a frame when seeing it makes the notes easier to understand: diagrams, charts, formulas worked on screen, slides or board writing with real content, code, maps, a step being demonstrated.
- Skip talking heads, title cards, logos, decoration, half-drawn or fading pictures, and frames that only repeat what the text already says.
- When several frames show the same thing being built up, take the most complete one.
- A section can have none, or several when each shows something different. Never use the same frame twice.
- The caption says what the picture shows and what to notice in it, in one or two sentences, naming its parts by label, colour or position."""

BLIND = """Screenshots: you can't see the pictures. The software picked frames that look like a diagram, slide, code or board writing, and marks in the transcript when each was on screen, with an id such as f221.
- Attach a frame only where the speaker is clearly describing something visual at that moment or the idea needs a picture. At most two per section. Never use the same frame twice.
- The caption says what was being explained when the picture was on screen. Don't claim details of the picture you can't know."""

DETAIL = {
    "standard": "Length: thorough but economical. Every main idea and example, about 80 to 150 words of notes per minute of dense explanation.",
    "deep": "Length: as detailed as the video allows. Keep every example, number, derivation step and side remark that carries information, so nothing of substance is lost by not watching.",
}

_str = {"type": "string"}


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _list(item):
    return {"type": "array", "items": item}


SECTION = _obj(heading=_str, start={"type": "string", "description": "Where the section begins, as m:ss or h:mm:ss"},
               cue=_str, body=_str, figures=_list(_obj(frame=_str, caption=_str)))
WRAP = {"title": {"type": "string", "description": "What the notes are about, as a short plain title"},
        "one_line": {"type": "string", "description": "The main point of the video in one sentence"},
        "summary": {"type": "string", "description": "One or two paragraphs a reader could use as a recap"},
        "takeaways": _list(_str), "terms": _list(_obj(term=_str, meaning=_str)),
        "questions": _list(_obj(question=_str, answer=_str))}
SCHEMA = _obj(title=WRAP["title"], one_line=WRAP["one_line"], sections=_list(SECTION), summary=WRAP["summary"],
              takeaways=WRAP["takeaways"], terms=WRAP["terms"], questions=WRAP["questions"])


def _brief(ctx):
    v = ctx["video"]
    bits = [f"Video: {v['title']}", f"Channel: {v['channel']}", f"Length: {clock(v['duration'])}",
            f"Captions: {'made by machine, so expect misheard words' if ctx['auto'] else 'written by a person'}"]
    if v.get("chapters"):
        bits.append("Chapters: " + "; ".join(f"{clock(c['t'])} {c['title']}" for c in v["chapters"]))
    ask = [f"Write the notes in {ctx['language']}.", DETAIL[ctx["detail"]]]
    if ctx.get("focus"):
        ask.append(f"The reader asked for this in particular: {ctx['focus']}")
    return "\n".join(bits), "\n".join(ask)


def _timeline(ctx, start=0, end=1e9):
    """Transcript lines and frames, merged in time order."""
    items = [(l["t"], 1, l) for l in ctx["lines"] if start <= l["t"] < end]
    items += [(f["t"], 0, f) for f in ctx["frames"] if start <= f["t"] < end]
    return sorted(items, key=lambda x: x[:2])


# ---------- checking what comes back

def tidy(raw, ctx):
    """Keeps only well-formed parts, and only pictures that really exist."""
    text = lambda x: str(x).strip() if isinstance(x, (str, int, float)) else ""
    rows = lambda x: [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []
    have, used, sections = {f["id"] for f in ctx["frames"]}, set(), []
    for s in rows(raw.get("sections")):
        body, start = text(s.get("body")), seconds(s.get("start"))
        figs = []
        for f in rows(s.get("figures")):
            fid = text(f.get("frame")).strip("[]")
            if fid in have and fid not in used:
                used.add(fid)
                figs.append({"frame": fid, "caption": text(f.get("caption"))})
        if not body and not figs:
            continue
        if start is None or start > ctx["video"]["duration"]:
            start = sections[-1]["start"] if sections else 0
        sections.append({"heading": text(s.get("heading")) or "Notes", "start": start, "cue": text(s.get("cue")),
                         "body": body, "figures": figs})
    if not sections:
        raise WriterError("The notes came back empty. Try again.")
    return {
        "title": text(raw.get("title")) or ctx["video"]["title"], "one_line": text(raw.get("one_line")),
        "summary": text(raw.get("summary")), "sections": sections,
        "takeaways": [text(t) for t in raw.get("takeaways") or [] if text(t)] if isinstance(raw.get("takeaways"), list) else [],
        "terms": [{"term": text(t.get("term")), "meaning": text(t.get("meaning"))} for t in rows(raw.get("terms")) if text(t.get("term"))],
        "questions": [{"question": text(q.get("question")), "answer": text(q.get("answer"))} for q in rows(raw.get("questions")) if text(q.get("question"))],
    }


# ---------- Claude

def _picture(path):
    im = Image.open(path).convert("RGB")
    im.thumbnail((960, 960))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def claude_request(ctx):
    about, ask = _brief(ctx)
    content, words = [], [about, "", "Transcript with the frames in place:"]
    for _, kind, x in _timeline(ctx):
        if kind:
            words.append(f"[{clock(x['t'])}] {x['text']}")
        else:
            words.append(f"Frame {x['id']}, on screen at {clock(x['t'])}:")
            content += [{"type": "text", "text": "\n".join(words)}, _picture(Path(ctx["folder"]) / f"{x['id']}.jpg")]
            words = []
    content.append({"type": "text", "text": "\n".join(words + ["", "End of transcript.", "", ask])})
    return {
        "model": CLAUDE_MODEL, "max_tokens": 64000,
        "system": RULES + "\n\n" + PICTURES,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        # if a safety check wrongly declines a lecture, another model takes over
        "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default",
        "messages": [{"role": "user", "content": content}],
    }


def claude_ready(cfg):
    if cfg.get("claude_key") or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    homes = [Path(os.environ["ANTHROPIC_CONFIG_DIR"])] if os.environ.get("ANTHROPIC_CONFIG_DIR") else []
    if os.environ.get("APPDATA"):
        homes.append(Path(os.environ["APPDATA"]) / "Anthropic")
    homes.append(Path.home() / ".config" / "anthropic")
    return any((h / "credentials" / "default.json").exists() for h in homes)


def claude(ctx, cfg, report):
    import anthropic
    if not claude_ready(cfg):
        raise WriterError("Claude isn't connected yet. Add a key in Settings.")
    client = anthropic.Anthropic(api_key=cfg["claude_key"]) if cfg.get("claude_key") else anthropic.Anthropic()
    report("Claude is reading the transcript and looking at the pictures", 0)
    out, seen = "", 0
    guess = 2500 + ctx["video"]["duration"] * (11 if ctx["detail"] == "deep" else 7)   # characters, for the bar
    try:
        with client.beta.messages.stream(**claude_request(ctx)) as stream:
            for piece in stream.text_stream:
                out += piece
                report(None, 0)   # lets a cancel through
                heads = re.findall(r'"heading"\s*:\s*"((?:[^"\\]|\\.)*)"', out)
                if len(heads) > seen:
                    seen = len(heads)
                    report(f"Writing: {json.loads(chr(34) + heads[-1] + chr(34))}", min(len(out) / guess, .95))
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise WriterError("Claude didn't accept the key. Check it in Settings.") from None
    except anthropic.RateLimitError:
        raise WriterError("Claude is getting too many requests from your account. Wait a minute and try again.") from None
    except anthropic.APIStatusError as e:
        if "credit balance" in str(e.message):
            raise WriterError("Your Claude Console account has no credit left. Add some under Billing, then try again.") from None
        raise WriterError(f"Claude returned an error ({e.status_code}): {e.message}"[:400]) from None
    except anthropic.APIConnectionError:
        raise WriterError("Claude couldn't be reached. Check your internet connection.") from None

    if msg.stop_reason == "refusal":
        raise WriterError("Claude declined to write notes for this video.")
    if msg.stop_reason == "max_tokens":
        raise WriterError("The notes ran past the length limit. Try again with the Standard length.")
    body = next((b.text for b in reversed(msg.content) if b.type == "text"), "")
    try:
        notes = tidy(json.loads(body), ctx)
    except json.JSONDecodeError:
        raise WriterError("The notes came back damaged. Try again.") from None
    u = msg.usage
    cost = (u.input_tokens * PRICE["in"] + u.output_tokens * PRICE["out"]
            + (u.cache_creation_input_tokens or 0) * PRICE["cache_write"]
            + (u.cache_read_input_tokens or 0) * PRICE["cache_read"]) / 1e6
    return notes, {"engine": "claude", "model": msg.model, "cost": round(cost, 3)}


# ---------- Groq

def _groq(cfg, path, payload=None, report=lambda m, f: None):
    req = urllib.request.Request(GROQ + path, data=json.dumps(payload).encode() if payload else None, headers={
        "Authorization": "Bearer " + cfg["groq_key"], "Content-Type": "application/json", "User-Agent": "yt-notes/1.0"})
    for attempt in range(8):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf8", "replace")
            try:
                detail = json.loads(detail)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                pass
            if e.code == 401:
                raise WriterError("Groq didn't accept the key. Check it in Settings.") from None
            if e.code in (429, 500, 502, 503) and attempt < 7:
                try:
                    wait = float(e.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = wait or 8 * (attempt + 1)
                if wait > 300:
                    raise WriterError(f"Groq's free limit is used up for now. It asks to wait {round(wait / 60)} minutes.") from None
                for left in range(int(wait) + 1, 0, -1):
                    report(f"Groq's free limit: carrying on in {left} s", None)
                    time.sleep(1)
                continue
            if e.code == 400 and "json" in detail.lower() and attempt < 2:
                continue   # it wrote invalid JSON; ask again
            raise WriterError(f"Groq returned an error: {detail}"[:400]) from None
        except (urllib.error.URLError, TimeoutError):
            if attempt >= 2:
                raise WriterError("Groq couldn't be reached. Check your internet connection.") from None
            time.sleep(3)
    raise WriterError("Groq kept refusing the request. Try again later.")


def groq_model(cfg):
    if cfg.get("groq_model"):
        return cfg["groq_model"]
    have = [m["id"] for m in _groq(cfg, "/models").get("data", [])]
    best = next((m for m in GROQ_PREFER if m in have), None)
    if not best:
        raise WriterError("Groq doesn't list a model I know. Type one in Settings; yours are: " + ", ".join(have[:12]))
    return best


def groq(ctx, cfg, report):
    if not cfg.get("groq_key"):
        raise WriterError("Groq isn't connected yet. Add a key in Settings.")
    model = groq_model(cfg)
    about, ask = _brief(ctx)

    def call(system, user, size):
        for _ in range(3):
            d = _groq(cfg, "/chat/completions", {
                "model": model, "max_tokens": size, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, report)
            try:
                data = json.loads(d["choices"][0]["message"]["content"])
                if isinstance(data, dict):
                    return data
            except (ValueError, KeyError, TypeError):
                pass
        raise WriterError("Groq kept returning damaged notes. Try again, or pick another model in Settings.")

    # free accounts allow little text at a time, so the video goes in parts
    parts, size, start = [], 0, 0
    for l in ctx["lines"]:
        size += len(l["text"])
        if size > 7500:
            parts.append((start, l["t"]))
            start, size = l["t"], 0
    parts.append((start, 1e9))

    shape = 'Answer with JSON only: {"sections":[{"heading":"","start":"m:ss","cue":"","body":"markdown","figures":[{"frame":"f221","caption":""}]}]}'
    strong = {f["id"] for f in ctx["frames"] if f["score"] >= .45}
    sections = []
    for i, (a, b) in enumerate(parts):
        report(f"Writing part {i + 1} of {len(parts)}", i / (len(parts) + 1))
        text = "\n".join(f"[{clock(t)}] {x['text']}" if kind else f"(frame {x['id']} on screen at {clock(t)})"
                         for t, kind, x in _timeline(ctx, a, b) if kind or x["id"] in strong)
        got = call(f"{RULES}\n\n{BLIND}\n\n{shape}",
                   f"{about}\n\nThis is part {i + 1} of {len(parts)} of the transcript. Write one to three sections for it.\n{ask}\n\n{text}", 4000)
        if isinstance(got.get("sections"), list):
            sections += got["sections"]
    report("Writing the summary and questions", len(parts) / (len(parts) + 1))
    gist = "\n\n".join(f"## {s.get('heading')}\n{s.get('body')}" for s in sections if isinstance(s, dict))[:16000]
    wrap = call('You finish a set of study notes. Answer with JSON only: {"title":"","one_line":"main point in one sentence",'
                '"summary":"one or two paragraphs","takeaways":["..."],"terms":[{"term":"","meaning":""}],'
                '"questions":[{"question":"","answer":""}]}', f"{about}\n{ask}\n\nThe notes:\n\n{gist}", 3000)
    return tidy({**wrap, "sections": sections}, ctx), {"engine": "groq", "model": model, "cost": 0}


# ---------- no AI

def plain(ctx, cfg, report):
    v = ctx["video"]
    marks = [(c["t"], c["title"]) for c in v.get("chapters") or []]
    if len(marks) < 2:
        marks, last = [], -999
        for l in ctx["lines"]:
            if l["t"] - last >= 180:
                marks.append((l["t"], f"From {clock(l['t'])}"))
                last = l["t"]
    sections = []
    for i, (t, title) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else 1e9
        lines = [l for l in ctx["lines"] if t <= l["t"] < end]
        body = "\n\n".join(f"[{clock(lines[j]['t'])}] " + " ".join(l["text"] for l in lines[j:j + 4]) for j in range(0, len(lines), 4))
        room = max(1, min(4, round((min(end, v["duration"]) - t) / 60)))
        best = sorted((f for f in ctx["frames"] if t <= f["t"] < end and f["score"] >= .45), key=lambda f: -f["score"])[:room]
        sections.append({"heading": title, "start": clock(t), "cue": "", "body": body,
                         "figures": [{"frame": f["id"], "caption": ""} for f in sorted(best, key=lambda f: f["t"])]})
    return tidy({"title": v["title"], "sections": sections}, ctx), {"engine": "plain", "model": "", "cost": 0}


ENGINES = {"claude": claude, "groq": groq, "plain": plain}
