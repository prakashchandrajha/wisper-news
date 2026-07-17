# User Guide — Whisper Live News Transcribe

Turn any **news YouTube video or live stream** into timestamped text, watch a
watchlist of India-market news sources **24/7**, and get alerted the moment
something tradable is said. Built to be driven **programmatically** (JSON API +
CLI) as well as from a browser.

This guide explains how to **clone and run the project on a fresh machine**
(Windows, macOS, or Linux).

> **Windows users:** PowerShell does **not** support `&&`. Use a newline between
> commands, or `;` — e.g. `cd frontend` then `npm run dev` on separate lines.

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

> The server needs to know where `ffmpeg` is. Either put `ffmpeg` on your **PATH**,
> or set the `FFMPEG_PATH` environment variable to the executable (see step 3).

---

## 2. Clone the repository

```bash
git clone <your-repo-url> whisper-news
cd whisper-news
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
pip install faster-whisper yt-dlp numpy pyyaml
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

You normally run **three** processes (in three terminals, from the project root):

**Terminal 1 — Backend API (port 8000):**
```bash
python server.py
```
Expected: `[+] transcription server on http://127.0.0.1:8000`

**Terminal 2 — Frontend UI (port 5173):**
```bash
cd frontend
npm run dev
```
Expected: `➜  Local:   http://localhost:5173/`

**Terminal 3 — 24/7 news monitor (optional but this is the main use):**
```bash
python monitor.py
```
Expected: prints `watching: <name>` for each source and `running. Ctrl+C to stop.`

Then open **http://localhost:5173**:
- **Browser mode:** paste a YouTube URL → pick a model → **Start** → live transcript.
- **Monitor mode:** the 🚩 **India-market alerts** panel populates automatically from
  the running `monitor.py` (no URL needed).

---

## 6. One-off transcription (JSON API + CLI)

For transcribing a **single** video on demand (instead of continuous monitoring).

### CLI
```bash
python agent_tool.py "https://www.youtube.com/watch?v=xxxx" \
    --model base --language en --translate --max-seconds 600
```
Prints one JSON object with `text` + `segments[{start,end,text}]` and exits.

Flags: `--model`, `--language`, `--translate`, `--max-seconds`,
`--keyword` (repeatable), `--webhook` (URL fired on keyword hit).

### HTTP
```bash
# blocking (returns full JSON when done)
curl -s -X POST http://127.0.0.1:8000/api/transcribe -H "Content-Type: application/json" \
  -d '{"url":"<URL>","model":"base","translate":true,"max_seconds":300,"keyword":["RBI","tariff"]}'

# live streaming (SSE)
curl -N "http://127.0.0.1:8000/api/stream?job=<JOB_ID>"   # after POST /api/start
```
The server auto-uses **CUDA if a GPU is present**, else `int8` CPU.

---

## 7. Continuous India-market news monitoring (24/7)

`monitor.py` loads a watchlist, keeps **every source transcribing 24/7**,
**auto-restarts** dropped streams (YouTube rate-limiting / blips) with backoff,
runs a **relevance filter** (`relevance.py`) so only India-market-material news
becomes an alert, and persists everything to SQLite (`news.db`) + a tail-able
`alerts.jsonl`. One Whisper model is shared across all sources.

### Configure the watchlist
```bash
cp sources.example.yaml sources.yaml
# edit sources.yaml: set your news channels + keywords
```
```yaml
model: base
window: 20
language: en
translate: true
webhook: https://your-agent.example.com/alert   # optional global webhook

keywords: [tariff, trump, war, rbi, rupee, sensex, nifty, export, import, gst, recession, fed]

sources:
  - name: "ET News"
    url: "https://www.youtube.com/watch?v=gbg1NTrf26Y"
    keywords: ["tariff", "rbi", "nifty", "rupee", "export"]
  - name: "CNBC"
    url: "https://www.youtube.com/watch?v=P857H4ej-MQ"
    keywords: ["tariff", "trump", "war", "sensex", "fed"]
  - name: "NDTV"
    url: "https://www.youtube.com/watch?v=beXH8O6tYr4"
    keywords: ["rbi", "gst", "recession", "nifty"]
  - name: "Business Today"
    url: "https://www.youtube.com/watch?v=KG3px-1bVXo"
    keywords: ["tariff", "rbi", "nifty", "sensex", "export", "rupee"]
```

### Run
```bash
python monitor.py            # reads sources.yaml
python monitor.py my_watchlist.yaml
```

### What the agent / you consume
- **SQLite** (`news.db`): `transcripts(...)` (every chunk) and
  `alerts(source, keywords, text, start, end, language, ts, relevance)`.
- **`alerts.jsonl`** — one JSON alert per line; **your agent tails this**:
  ```json
  {"ts":"2026-...","source":"CNBC","keywords":["tariff"],"text":"...",
   "language":"en","start":123.4,"end":143.4,
   "relevance":{"is_market_relevant":true,"sectors":["IT","Pharma"],
                "sentiment":"negative","rationale":"Tariff threat on Indian exports."}}
  ```
- **Webhook** (if configured): a `POST` is fired the instant a keyword is detected.
- **UI panel**: the 🚩 India-market alerts panel in the browser reads `GET /api/alerts`
  and shows the same feed (source, sentiment, sectors, quote, rationale).

### The relevance filter (`relevance.py`)
Every chunk is judged by `RelevanceFilter`. Only
`relevance.is_market_relevant == true` becomes an alert. The verdict includes
`confidence`, `entities`, `sectors` (Nifty/BankNifty/IT/Pharma/...), `sentiment`,
`india_link`, and `rationale`. Engine is **pluggable**:
- **RuleEngine** (default) — fast, offline, no API.
- **LLMEngine** — set `OPENAI_API_KEY` (optionally `OPENAI_BASE_URL` for a local
  model) to upgrade to an LLM judge. No code change needed.

---

## 8. Testing / verification helpers

These exist so you can confirm the pipeline without waiting for real news.
**Remove them for production.**

- **`test_mode: true`** in `sources.yaml` → every chunk becomes an alert
  (relevance gate bypassed). The UI shows a 🧪 TEST MODE banner + TEST badges.
  Delete the line for production.
- **`test_alerts.py`** — inject/clear sample alerts:
  ```bash
  python test_alerts.py          # adds 3 sample India-market alerts
  python test_alerts.py --clear  # wipes alerts + transcripts
  ```

Quick health check:
```bash
python -c "import sqlite3;c=sqlite3.connect('news.db');print('chunks',c.execute('select count(*) from transcripts').fetchone()[0],'| alerts',c.execute('select count(*) from alerts').fetchone()[0])"
```

---

## 9. Notes & troubleshooting

- **Model choice:** `tiny`/`base`/`small` are fast on CPU. `medium`/`large`/`turbo` are accurate but slow without a **GPU**. With a CUDA GPU, install the GPU build of PyTorch for a large speedup.
- **First text takes a moment:** the model loads, then buffers ~20 s of audio before the first transcription. On CPU with a large model this can take a few minutes.
- **`Failed to contact backend`:** `python server.py` is not running or port 8000 is blocked.
- **No audio / truncated stream:** YouTube may rate-limit repeated requests; the monitor auto-retarts with backoff.
- **Alerts panel empty but chunks rising:** normal — nothing India-market-material said yet (relevance gate working).
- **Port already in use:** `--port 8001` on `server.py`; update the Vite proxy in `frontend/vite.config.js`.

---

## 10. Project layout

```
whisper-news/
├── server.py            # backend: yt-dlp + ffmpeg + faster-whisper, SSE + JSON API + /api/alerts
├── agent_tool.py        # CLI: prints structured JSON transcript (single video)
├── monitor.py           # 24/7 supervisor: watchlist, auto-restart, persistence
├── relevance.py         # India-market relevance filter (Rule / LLM engine)
├── test_alerts.py       # TEST helper: inject/clear sample alerts
├── sources.yaml         # YOUR watchlist (gitignored; copy from sources.example.yaml)
├── sources.example.yaml # watchlist template
├── live_transcribe.py   # CLI alternative (prints transcript to terminal)
├── frontend/            # React + Vite UI (transcript + 🚩 alerts panel)
├── whisper/             # original OpenAI Whisper package (reference)
├── requirements.txt
└── USERGUIDE.md
```
