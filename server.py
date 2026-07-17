import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from queue import Queue, Empty
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import numpy as np
from faster_whisper import WhisperModel

try:
    import torch
    _HAS_CUDA = torch.cuda.is_available()
except Exception:
    _HAS_CUDA = False

FFMPEG = os.environ.get("FFMPEG_PATH") or r"C:\Users\acer\AppData\Local\Temp\ffmpeg\ffmpeg-8.1.2-essentials_build\bin\ffmpeg.exe"

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2  # s16le
MAX_RETRIES = 3
CONTEXT_TAIL = 200  # chars of previous transcript fed back for coherence

MODEL_ALIASES = {"large": "large-v3", "turbo": "turbo"}


def _resolve_model(name):
    return MODEL_ALIASES.get(name, name)


def _device():
    if _HAS_CUDA:
        return "cuda", "float16"
    return "cpu", "int8"


def _csv(value):
    if not value or not isinstance(value, str):
        return None
    return [v.strip() for v in value.split(",") if v.strip()]


def _match_alerts(text, keywords):
    if not keywords or not text:
        return []
    low = text.lower()
    hits = []
    for kw in keywords:
        k = kw.lower().strip()
        if k and k in low:
            hits.append(kw)
    return hits


def _post(req):
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass


def _fire_webhook(webhook, payload):
    if not webhook:
        return
    try:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            webhook, data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        threading.Thread(target=_post, args=(req,), daemon=True).start()
    except Exception:
        pass


def _spawn_pipeline(url):
    yt = subprocess.Popen(
        [sys.executable, "-m", "yt_dlp", "-f", "bestaudio/worst",
         "--ffmpeg-location", FFMPEG, "-o", "-", url],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    ff = subprocess.Popen(
        [FFMPEG, "-i", "pipe:0", "-f", "s16le", "-ac", "1",
         "-ar", str(SAMPLE_RATE), "pipe:1"],
        stdin=yt.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    yt.stdout.close()
    return yt, ff


def _read_audio(ff, chunk_bytes, window, max_seconds, buf, consumed_secs):
    """Read up to one chunk worth of audio. Returns (data, reached_chunk, stopped)."""
    while True:
        if buf and len(buf) >= chunk_bytes:
            return buf, True, False
        if max_seconds and consumed_secs >= max_seconds:
            return buf, False, True
        data = ff.stdout.read(8192)
        if not data:
            return buf, False, True
        buf += data
        consumed_secs += len(data) / (SAMPLE_RATE * BYTES_PER_SAMPLE)


def _process(url, model, window, language, translate, max_seconds, on_chunk, job=None):
    """Stream the URL, transcribe in chunks, call on_chunk(segments, text, lang, start, end)
    for each chunk. Returns total audio seconds consumed."""
    chunk_bytes = int(window * SAMPLE_RATE * BYTES_PER_SAMPLE)
    yt, ff = _spawn_pipeline(url)
    if job is not None:
        job["procs"] = (yt, ff)

    initial_prompt = None
    prev_text = ""
    buf = b""
    consumed = 0.0
    total = 0

    while True:
        buf, ready, stopped = _read_audio(ff, chunk_bytes, window, max_seconds, buf, consumed)
        if not ready:
            break
        audio = np.frombuffer(buf[:chunk_bytes], dtype=np.int16).astype(np.float32) / 32768.0
        buf = buf[chunk_bytes:]
        seg_start = consumed
        segments, info = model.transcribe(
            audio,
            beam_size=5,
            vad_filter=True,
            language=language,
            task="translate" if translate else "transcribe",
            initial_prompt=initial_prompt,
        )
        chunk_segs = []
        text = ""
        for s in segments:
            gstart = round(seg_start + s.start, 2)
            gend = round(seg_start + s.end, 2)
            chunk_segs.append({"start": gstart, "end": gend, "text": s.text.strip()})
            text += s.text
        text = text.strip()
        lang = getattr(info, "language", language)
        if text:
            on_chunk(chunk_segs, text, lang, round(seg_start, 2), round(seg_start + window, 2))
            prev_text = (prev_text + " " + text)[-CONTEXT_TAIL * 4:]
            initial_prompt = prev_text[-CONTEXT_TAIL:]
        consumed += window
        total += chunk_bytes

    for p in (ff, yt):
        try:
            if p and p.poll() is None:
                p.terminate()
        except Exception:
            pass
    return total / (SAMPLE_RATE * BYTES_PER_SAMPLE)


def run_transcription(url, model_name, window, job, language=None, translate=False,
                      max_seconds=0, keywords=None, webhook=None):
    out = job["queue"]
    model = None
    try:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        resolved = _resolve_model(model_name)
        out.put({"type": "status", "message": f"loading whisper '{resolved}'..."})
        dev, ct = _device()
        out.put({"type": "status", "message": f"device={dev} compute={ct}"})
        model = WhisperModel(
            resolved, device=dev, compute_type=ct,
            cpu_threads=max(1, (os.cpu_count() or 4) - 1),
        )
        out.put({"type": "status", "message": f"loaded whisper '{resolved}'"})
        out.put({"type": "status", "message": "streaming audio; transcribing..."})

        def on_chunk(segs, text, lang, start, end):
            out.put({"type": "text", "text": text, "language": lang,
                     "start": start, "end": end, "segments": segs})
            hits = _match_alerts(text, keywords)
            if hits:
                alert = {"type": "alert", "keywords": hits, "text": text,
                         "language": lang, "start": start, "end": end, "segments": segs}
                out.put(alert)
                _fire_webhook(webhook, alert)

        for attempt in range(1, MAX_RETRIES + 1):
            yt, ff = job.get("procs") or (None, None)
            for p in (ff, yt):
                try:
                    if p and p.poll() is None:
                        p.terminate()
                except Exception:
                    pass
            dur = _process(url, model, window, language, translate, max_seconds, on_chunk, job)
            if dur >= window:
                break
            out.put({"type": "status", "message": f"stream interrupted, retrying ({attempt}/{MAX_RETRIES})..."})
            time.sleep(2)
        out.put({"type": "status", "message": "finished"})
    except Exception as e:
        out.put({"type": "error", "message": str(e)})
    finally:
        yt, ff = job.get("procs") or (None, None)
        for p in (ff, yt):
            try:
                if p and p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        if model is not None:
            try:
                model.unload_model()
            except Exception:
                pass
        out.put({"type": "end"})


def transcribe_blocking(url, model_name, window, language=None, translate=False,
                        max_seconds=0, keywords=None, webhook=None):
    """Run to completion and return a structured dict (for agents / CLI)."""
    resolved = _resolve_model(model_name)
    dev, ct = _device()
    model = WhisperModel(
        resolved, device=dev, compute_type=ct,
        cpu_threads=max(1, (os.cpu_count() or 4) - 1),
    )
    all_segs = []
    texts = []
    alerts = []
    lang = language
    duration = 0.0

    def on_chunk(segs, text, l, start, end):
        nonlocal lang, duration
        all_segs.extend(segs)
        texts.append(text)
        lang = l
        duration = max(duration, end)
        hits = _match_alerts(text, keywords)
        if hits:
            alert = {"keywords": hits, "text": text, "language": l,
                     "start": start, "end": end, "segments": segs}
            alerts.append(alert)
            _fire_webhook(webhook, alert)

    duration = _process(url, model, window, language, translate, max_seconds, on_chunk)
    try:
        model.unload_model()
    except Exception:
        pass
    return {
        "status": "ok",
        "url": url,
        "model": resolved,
        "language": lang,
        "translated_to_english": bool(translate),
        "duration": round(duration, 2),
        "text": " ".join(texts).strip(),
        "segments": all_segs,
        "alerts": alerts,
    }


# ----------------------------- HTTP server -----------------------------

jobs = {}
jobs_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = self.path.rstrip("/")
        if path == "/api/start":
            data = self._read_json()
            url = data.get("url")
            if not url:
                return self._send_json({"error": "url required"}, 400)
            model = data.get("model", "base")
            window = float(data.get("window", 20))
            language = data.get("language")
            translate = bool(data.get("translate", False))
            max_seconds = float(data.get("max_seconds", 0) or 0)
            keywords = data.get("keywords") or _csv(data.get("keyword"))
            webhook = data.get("webhook") or os.environ.get("ALERT_WEBHOOK")
            job_id = uuid.uuid4().hex
            job = {"queue": Queue(), "procs": (), "model": model}
            with jobs_lock:
                jobs[job_id] = job
            t = threading.Thread(
                target=run_transcription,
                args=(url, model, window, job, language, translate, max_seconds, keywords, webhook),
                daemon=True,
            )
            t.start()
            return self._send_json({"job_id": job_id, "model": model, "window": window})

        if path == "/api/stop":
            data = self._read_json()
            job_id = data.get("job_id")
            with jobs_lock:
                job = jobs.pop(job_id, None)
            if job:
                for p in job.get("procs", ()):
                    try:
                        if p and p.poll() is None:
                            p.terminate()
                    except Exception:
                        pass
                return self._send_json({"ok": True})
            return self._send_json({"ok": False, "error": "unknown job"}, 404)

        if path == "/api/transcribe":
            # Blocking: returns full structured transcript as JSON.
            data = self._read_json()
            url = data.get("url")
            if not url:
                return self._send_json({"status": "error", "message": "url required"}, 400)
            try:
                result = transcribe_blocking(
                    url,
                    data.get("model", "base"),
                    float(data.get("window", 20)),
                    data.get("language"),
                    bool(data.get("translate", False)),
                    float(data.get("max_seconds", 0) or 0),
                    data.get("keywords") or _csv(data.get("keyword")),
                    data.get("webhook") or os.environ.get("ALERT_WEBHOOK"),
                )
                return self._send_json(result)
            except Exception as e:
                return self._send_json({"status": "error", "message": str(e)}, 500)

        self._send_json({"error": "not found"}, 404)

    def do_GET(self):
        if self.path.startswith("/api/alerts"):
            # Same India-material alerts the agent consumes (from news.db).
            try:
                import sqlite3
                db = os.environ.get("NEWS_DB", "news.db")
                conn = sqlite3.connect(db)
                rows = conn.execute(
                    "SELECT source, keywords, text, start, end, language, ts, relevance "
                    "FROM alerts ORDER BY id DESC LIMIT 200"
                ).fetchall()
                conn.close()

                # Test-mode flag: from sources.yaml or env (mirrors monitor.py).
                test_mode = bool(os.environ.get("TEST_MODE"))
                yml = os.environ.get("SOURCES_YAML", "sources.yaml")
                if not test_mode and os.path.exists(yml):
                    try:
                        import yaml
                        with open(yml, encoding="utf-8") as f:
                            test_mode = bool(yaml.safe_load(f).get("test_mode", False))
                    except Exception:
                        pass

                out = []
                for r in rows:
                    rel = None
                    try:
                        rel = json.loads(r[7]) if r[7] else None
                    except Exception:
                        pass
                    out.append({
                        "source": r[0],
                        "keywords": json.loads(r[1]) if r[1] else [],
                        "text": r[2],
                        "start": r[3],
                        "end": r[4],
                        "language": r[5],
                        "ts": r[6],
                        "relevance": rel,
                    })
                return self._send_json({"count": len(out), "test_mode": test_mode, "alerts": out})
            except Exception as e:
                return self._send_json({"error": str(e)}, 500)

        if self.path.startswith("/api/stream"):
            qs = parse_qs(urlparse(self.path).query)
            job_id = (qs.get("job") or [""])[0]
            with jobs_lock:
                job = jobs.get(job_id)
            if not job:
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self._cors()
                self.end_headers()
                self.wfile.write(json.dumps({"error": "unknown job"}).encode("utf-8"))
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self._cors()
            self.end_headers()

            queue = job["queue"]
            try:
                while True:
                    try:
                        msg = queue.get(timeout=15)
                    except Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    if msg.get("type") == "end":
                        self.wfile.write(b"event: end\ndata: {}\n\n")
                        self.wfile.flush()
                        break
                    payload = json.dumps(msg, ensure_ascii=False)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with jobs_lock:
                    jobs.pop(job_id, None)
            return

        self._send_json({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser(description="Streaming Whisper transcription server.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[+] transcription server on http://{args.host}:{args.port}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
