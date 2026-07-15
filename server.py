import argparse
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from queue import Queue, Empty
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import numpy as np
from faster_whisper import WhisperModel

FFMPEG = os.environ.get("FFMPEG_PATH") or r"C:\Users\acer\AppData\Local\Temp\ffmpeg\ffmpeg-8.1.2-essentials_build\bin\ffmpeg.exe"

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2  # s16le
MAX_RETRIES = 3
CONTEXT_TAIL = 200  # chars of previous transcript fed back for coherence

# faster-whisper model names
MODEL_ALIASES = {"large": "large-v3", "turbo": "turbo"}

jobs = {}
jobs_lock = threading.Lock()


def _resolve_model(name):
    return MODEL_ALIASES.get(name, name)


def _stream_once(url, model, window, out, job, prev_text):
    chunk_bytes = int(window * SAMPLE_RATE * BYTES_PER_SAMPLE)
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
    job["procs"] = (yt, ff)

    initial_prompt = prev_text[-CONTEXT_TAIL:] if prev_text else None
    buf = b""
    total = 0
    while True:
        data = ff.stdout.read(8192)
        if not data:
            break
        total += len(data)
        buf += data
        if len(buf) >= chunk_bytes:
            audio = np.frombuffer(buf[:chunk_bytes], dtype=np.int16).astype(np.float32) / 32768.0
            buf = buf[chunk_bytes:]
            segments, info = model.transcribe(
                audio,
                beam_size=5,
                vad_filter=False,
                initial_prompt=initial_prompt,
            )
            text = "".join(seg.text for seg in segments).strip()
            lang = getattr(info, "language", None)
            if text:
                out.put({"type": "text", "text": text, "language": lang})
                prev_text = (prev_text + " " + text)[-CONTEXT_TAIL * 4:]
                initial_prompt = prev_text[-CONTEXT_TAIL:]
    return total


def run_transcription(url, model_name, window, job):
    out = job["queue"]
    model = None
    prev_text = ""
    try:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

        resolved = _resolve_model(model_name)
        out.put({"type": "status", "message": f"loading whisper '{resolved}'..."})
        model = WhisperModel(
            resolved,
            device="cpu",
            compute_type="int8",
            cpu_threads=max(1, (os.cpu_count() or 4) - 1),
        )
        out.put({"type": "status", "message": f"loaded whisper '{resolved}'"})

        out.put({"type": "status", "message": "streaming audio; transcribing..."})

        for attempt in range(1, MAX_RETRIES + 1):
            yt, ff = job.get("procs") or (None, None)
            for p in (ff, yt):
                try:
                    if p and p.poll() is None:
                        p.terminate()
                except Exception:
                    pass
            total = _stream_once(url, model, window, out, job, prev_text)
            if total >= int(window * SAMPLE_RATE * BYTES_PER_SAMPLE):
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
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
        if self.path.rstrip("/") == "/api/start":
            data = self._read_json()
            url = data.get("url")
            model = data.get("model", "base")
            window = float(data.get("window", 20))
            if not url:
                return self._send_json({"error": "url required"}, 400)
            job_id = uuid.uuid4().hex
            job = {"queue": Queue(), "procs": (), "model": model}
            with jobs_lock:
                jobs[job_id] = job
            t = threading.Thread(
                target=run_transcription, args=(url, model, window, job), daemon=True
            )
            t.start()
            return self._send_json({"job_id": job_id, "model": model, "window": window})

        if self.path.rstrip("/") == "/api/stop":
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

        self._send_json({"error": "not found"}, 404)

    def do_GET(self):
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
