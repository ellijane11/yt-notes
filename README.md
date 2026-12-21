# Video notes

Paste a YouTube link and get detailed study notes, with screenshots of the diagrams, slides, code and board writing placed next to the text they explain.

## Start

Double-click `start.bat`. The first start sets itself up, which takes a minute or two. The app opens at http://localhost:8477. Close the black window to stop it.

It needs Python 3.10 or newer, ffmpeg (`winget install Gyan.FFmpeg`) and Node.js, which YouTube downloads use.

## Share a link

Double-click `share.bat` instead of `start.bat` to get a public link through Cloudflare's free tunnel. The window shows the link and a password; visitors need the password (any username). The link works while that window is open.

The fixed link https://ellijane11.github.io/yt-notes/ always forwards to the current one: `share.bat` saves it in this repo's website field (through the GitHub CLI, `gh`), and `docs/index.html` looks it up. When nothing is being shared, that page says the app is offline. Videos are still downloaded on this computer. The first share downloads Cloudflare's tunnel program, about 60 MB.

## Who writes the notes

| Choice | What it does | Cost |
|---|---|---|
| Claude | Reads the transcript and looks at every candidate screenshot, keeps the ones that help and writes a caption for each | About 2¢ per minute of video |
| Groq | Reads the transcript only. Screenshots are offered to it by time and picked by how much they look like a diagram | Free with a Groq key |
| No AI | The transcript under the video's chapter headings, with the clearest screenshots | Free |

To connect Claude, either install Anthropic's `ant` tool and run `ant auth login` in a terminal, or paste an API key from platform.claude.com into Settings. That is a Console account, billed separately from a claude.ai plan. A Groq key is free at console.groq.com/keys.

## How the screenshots are chosen

The video is sampled once a second. Each second is scored for looking like a drawing, slide or board: strong lines on flat areas, few colours, little skin, and above all stillness, which is what separates a lecturer from the blackboard behind them. The video is then cut wherever the picture changes. From each stretch the fullest, stillest moment is kept, so a diagram that is drawn bit by bit is captured once it is finished, and repeats are merged. Claude then decides which of these candidates belong in the notes.

## On the notes page

- Click any time stamp to play that moment in the video.
- Screenshot this moment: grabs the frame the player is on and adds it to that part of the notes.
- Swap or remove a picture; edit a section's text, heading, margin question or captions; delete a section. Undo is offered after each change.
- Transcript tab: search what was said and jump to it.
- Write again: rewrite the notes with another writer, length or focus. The video isn't downloaded again, and the previous version is kept.
- Export as Markdown with an images folder (for Obsidian), as a single web page with the pictures inside, or print to PDF.

## Where things are kept

- Notes and screenshots: the `library` folder here.
- Settings and API keys: `%USERPROFILE%\.yt-notes\settings.json`. Keys are only sent to the service they belong to.
- The video file is downloaded to a temporary folder and deleted once the screenshots are taken.

Videos without captions are transcribed on this computer if faster-whisper is installed (`%USERPROFILE%\.yt-notes\venv\Scripts\pip install faster-whisper`).

## Files

- `app.py`: the local server, jobs, library and exports
- `youtube.py`: video details, captions and downloads through yt-dlp
- `frames.py`: finding the moments worth a screenshot
- `writer.py`: the instructions and the three ways of writing notes
- `static/`: the page. `static/vendor` holds marked, DOMPurify and KaTeX (MIT, Apache-2.0/MPL-2.0 and MIT; licences in `static/vendor/licenses`).
