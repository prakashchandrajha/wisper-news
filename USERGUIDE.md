# User Guide — Whisper Live Transcribe

Stream any YouTube video and see its transcription update live in your browser.

This guide explains how to **clone and run the project on a fresh machine** (Windows, macOS, or Linux).

---

## 1. Prerequisites

Install these once on the new system:

| Tool | Version | Check |
|------|---------|-------|
| Git | any recent | `git --version` |
| Python | 3.10+ | `python --version` |
| Node.js + npm | Node 18+ | `node -v` / `npm -v` |
| ffmpeg | any recent | `ffmpeg -version` |

### Install ffmpeg
- **Windows**: download the *essentials* build from https://www.gyan.dev/ffmpeg/builds/ , unzip it, and note the path to `bin\ffmpeg.exe`.
- **macOS**: `brew install ffmpeg`
- **Linux (Debian/Ubuntu)**: `sudo apt install ffmpeg`
- **Verify**: `ffmpeg -version` prints the version.

> The server needs to know where `ffmpeg` is. Either put `ffmpeg` on your **PATH**, or set the `FFMPEG_PATH` environment variable to the executable (see step 3).

---

## 2. Clone the repository

```bash
git clone <your-repo-url> whisper-live
cd whisper-live
```

---

## 3. Backend setup (Python)

```bash
# (optional but recommended) create a virtual environment
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate

# install dependencies
pip install --upgrade pip
pip install faster-whisper yt-dlp numpy
```

### Point the server at ffmpeg
If `ffmpeg` is **not** on your PATH, tell the server where it is. Choose one:

- **Environment variable** (recommended):
  ```bash
  # Windows (PowerShell)
  $env:FFMPEG_PATH = "C:\path\to\ffmpeg\bin\ffmpeg.exe"
  # macOS / Linux
  export FFMPEG_PATH=/usr/bin/ffmpeg
  ```
- Or simply ensure `ffmpeg` is reachable by running `ffmpeg -version` from the same terminal.

> First run will also **download the Whisper model** you select (e.g. `base` ≈ 140 MB) — an internet connection is required.

---

## 4. Frontend setup (React / Vite)

```bash
cd frontend
npm install
```

---

## 5. Run the app

Open **two terminals** in the project root.

**Terminal 1 — Backend (port 8000):**
```bash
python server.py
```
You should see:
```
[+] transcription server on http://127.0.0.1:8000
```

**Terminal 2 — Frontend (port 5173):**
```bash
cd frontend
npm run dev
```
You should see:
```
➜  Local:   http://localhost:5173/
```

Now open **http://localhost:5173** in your browser:
1. Paste a YouTube URL.
2. Pick a model from the dropdown (`base` / `small` are fastest on CPU).
3. Click **Start**.

The transcript appears live as the video plays. Use **Copy** / **Download .txt** to save it. Click **Stop** when done.

---

## 6. Using it as an agent tool (JSON API)

The app is built to be called **programmatically**, not just from the browser. Every transcript is returned as structured **JSON with timestamps**, so an agent can parse it, search it, or react to what was said at a specific time.

### Option A — CLI (shell out from the agent)

```bash
python agent_tool.py "https://www.youtube.com/watch?v=xxxx" \
    --model base --language hi --translate --max-seconds 300
```

Prints a single JSON object to **stdout** and exits:

```json
{
  "status": "ok",
  "url": "https://www.youtube.com/watch?v=xxxx",
  "model": "base",
  "language": "hi",
  "translated_to_english": true,
  "duration": 287.4,
  "text": "full transcript text ...",
  "segments": [
    { "start": 0.0,  "end": 4.2,  "text": "..." },
    { "start": 4.2,  "end": 9.1,  "text": "..." }
  ]
}
```

Flags:
- `--model` — `tiny`/`base`/`small`/`medium`/`large`/`turbo`
- `--language` — force a code (`hi`, `en`, …); omit for auto-detect
- `--translate` — translate the output to English
- `--max-seconds` — stop after N seconds of audio (e.g. transcribe only the first 5 min of a live stream)
- `--keyword` — alert term; repeatable, e.g. `--keyword buy --keyword "support level"`
- `--webhook` — URL that receives a POST the moment a keyword is detected

### Keyword alerts & webhooks (for trading agents)

Pass one or more keywords and an optional webhook. Whenever a transcribed chunk
contains a keyword, the tool fires a `POST` to your webhook with the match and
timestamp, and includes all matches in the final JSON.

**CLI:**
```bash
python agent_tool.py "<URL>" --keyword buy --keyword "support" \
    --webhook https://your-agent.example.com/alert
```

**HTTP (blocking):**
```bash
curl -s -X POST http://127.0.0.1:8000/api/transcribe -H "Content-Type: application/json" \
  -d '{"url":"<URL>","keyword":["buy","support"],"webhook":"https://your-agent.example.com/alert"}'
```
(The `webhook` field may also be set once via the `ALERT_WEBHOOK` environment variable.)

**Live SSE:** add the same `keyword`/`webhook` fields to the `/api/start` body. Each match is
emitted as an `alert` event:
```json
{"type":"alert","keywords":["buy"],"text":"...they said buy the dip...",
 "language":"hi","start":123.4,"end":143.4,
 "segments":[{"start":123.4,"end":128.0,"text":"..."}]}
```

Alert JSON sent to the webhook:
```json
{"keywords":["buy"],"text":"...","language":"hi","start":123.4,"end":143.4,"segments":[...]}
```

The blocking API result also includes an `"alerts"` array with every match.

### Option B — HTTP API (server must be running)

**Blocking (request/response) — simplest for an agent:**
```bash
curl -s -X POST http://127.0.0.1:8000/api/transcribe \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=xxxx","model":"base","translate":true,"max_seconds":300}'
```
Returns the same JSON object above when transcription finishes.

**Streaming (live) — for reacting in real time:**
```bash
curl -N "http://127.0.0.1:8000/api/stream?job=<JOB_ID>"
```
First `POST` to `/api/start` (same JSON body) to get a `job_id`, then read the SSE stream. Each `data:` line is one of:
```json
{"type":"status","message":"..."}
{"type":"text","text":"...","language":"hi","start":40.0,"end":60.0,
 "segments":[{"start":40.1,"end":42.3,"text":"..."}]}
{"type":"error","message":"..."}
```
The stream ends with an `event: end` message.

### Auto device
The server uses **CUDA automatically if a GPU is present**, otherwise `int8` CPU. No config needed.

## 7. Notes & troubleshooting

- **Model choice:** `tiny`/`base`/`small` are fast on CPU. `medium`/`large`/`turbo` are accurate but slow without a **GPU**. With a CUDA GPU, install the GPU build of PyTorch for a large speedup.
- **First text takes a moment:** the model loads, then it buffers ~20 s of audio before the first transcription. On CPU with a large model this can take a few minutes.
- **`Failed to contact backend`:** the backend (`python server.py`) is not running or port 8000 is blocked. Start it and retry.
- **No audio / truncated stream:** YouTube may rate-limit repeated requests. Click **Stop** then **Start** again; the server auto-retries interrupted streams.
- **Port already in use:** stop the old process, or change `--port` (`python server.py --port 8001`) and update the Vite proxy in `frontend/vite.config.js`.

---

## 7. Project layout

```
whisper-live/
├── server.py            # Python backend: yt-dlp + ffmpeg + faster-whisper, SSE + JSON API
├── agent_tool.py        # CLI that prints structured JSON transcript (for agent use)
├── live_transcribe.py   # CLI alternative (prints transcript to terminal)
├── frontend/            # React + Vite UI
│   ├── src/App.jsx      # main UI (URL input, live transcript, copy/download)
│   ├── vite.config.js   # dev server + /api proxy to backend
│   └── package.json
├── whisper/             # original OpenAI Whisper package (kept for reference)
├── requirements.txt
└── USERGUIDE.md
```
