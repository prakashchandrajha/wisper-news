"""Continuous news monitor.

Loads a watchlist of YouTube sources from a YAML file, keeps each one
transcribing 24/7, auto-restarts dropped streams (YouTube rate-limiting /
network blips), and persists every transcript chunk + keyword alert to SQLite
and a tail-able alerts.jsonl file for an agent to consume.

Reuses the transcription engine in server.py (single Whisper model shared
across all sources, GPU auto-detected).

Usage:
    python monitor.py                 # reads sources.yaml
    python monitor.py my_watchlist.yaml
"""
import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone

import yaml
from server import (
    _resolve_model,
    _device,
    WhisperModel,
    _process,
    _match_alerts,
    _fire_webhook,
)
from relevance import RelevanceFilter

DB_PATH = os.environ.get("NEWS_DB", "news.db")
ALERTS_JSONL = os.environ.get("NEWS_ALERTS", "alerts.jsonl")


def _now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, db=DB_PATH):
        self.conn = sqlite3.connect(db, check_same_thread=False)
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS transcripts(
                   id INTEGER PRIMARY KEY, source TEXT, start REAL, end REAL,
                   text TEXT, language TEXT, ts TEXT)"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS alerts(
                   id INTEGER PRIMARY KEY, source TEXT, keywords TEXT,
                   text TEXT, start REAL, end REAL, language TEXT, ts TEXT,
                   relevance TEXT)"""
        )
        self.conn.commit()
        self.lock = threading.Lock()

    def add_transcript(self, source, start, end, text, lang):
        with self.lock:
            self.conn.execute(
                "INSERT INTO transcripts(source, start, end, text, language, ts) "
                "VALUES(?,?,?,?,?,?)",
                (source, start, end, text, lang, _now()),
            )
            self.conn.commit()

    def add_alert(self, source, keywords, text, start, end, lang, verdict=None):
        with self.lock:
            self.conn.execute(
                "INSERT INTO alerts(source, keywords, text, start, end, language, ts, relevance) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (source, json.dumps(keywords), text, start, end, lang, _now(),
                 json.dumps(verdict) if verdict else None),
            )
            self.conn.commit()


class Monitor:
    def __init__(self, cfg, store):
        self.cfg = cfg
        self.store = store
        self.test_mode = bool(cfg.get("test_mode", False))
        if self.test_mode:
            print("[monitor] TEST MODE on: every chunk becomes an alert (relevance gate bypassed)", file=sys.stderr)
        self.filter = RelevanceFilter()
        self.stop = threading.Event()
        self.threads = []
        self.model = self._load_model()

    def _load_model(self):
        resolved = _resolve_model(self.cfg.get("model", "base"))
        dev, ct = _device()
        print(f"[monitor] loading '{resolved}' on {dev}/{ct}", file=sys.stderr)
        return WhisperModel(
            resolved,
            device=dev,
            compute_type=ct,
            cpu_threads=max(1, (os.cpu_count() or 4) - 1),
        )

    def _on_chunk(self, src, test_mode=False):
        def cb(segs, text, lang, start, end):
            self.store.add_transcript(src["name"], start, end, text, lang)
            kws = src.get("keywords") or self.cfg.get("keywords")
            hits = _match_alerts(text, kws)
            # In TEST MODE every chunk is alerted so the pipeline is verifiable.
            if not hits and not self.test_mode:
                return

            # India-market relevance gate: only material news becomes an alert.
            if test_mode:
                verdict = {
                    "is_market_relevant": True,
                    "confidence": 1.0,
                    "entities": hits,
                    "sectors": [],
                    "sentiment": "test",
                    "india_link": "TEST MODE",
                    "rationale": "Test mode: relevance gate bypassed.",
                }
            else:
                verdict = self.filter.judge(text, hits)
            if not verdict.get("is_market_relevant"):
                print(
                    f"[monitor] skip {src['name']} (not India-relevant): "
                    f"{verdict.get('rationale','')}", file=sys.stderr,
                )
                return

            alert = {
                "ts": _now(),
                "source": src["name"],
                "keywords": hits,
                "text": text,
                "language": lang,
                "start": start,
                "end": end,
                "segments": segs,
                "relevance": verdict,
            }
            self.store.add_alert(src["name"], hits, text, start, end, lang, verdict)
            with open(ALERTS_JSONL, "a", encoding="utf-8") as f:
                f.write(json.dumps(alert, ensure_ascii=False) + "\n")
            wh = (
                src.get("webhook")
                or self.cfg.get("webhook")
                or os.environ.get("ALERT_WEBHOOK")
            )
            _fire_webhook(wh, alert)
            print(
                f"[monitor] ALERT {src['name']} {hits} "
                f"[{verdict.get('sentiment')}] {verdict.get('sectors')}: {text[:80]}",
                file=sys.stderr,
            )

        return cb

    def _loop(self, src):
        window = float(self.cfg.get("window", 20))
        lang = src.get("language", self.cfg.get("language"))
        translate = bool(src.get("translate", self.cfg.get("translate", False)))
        backoff = 5
        while not self.stop.is_set():
            try:
                _process(
                    src["url"], self.model, window, lang, translate, 0,
                    self._on_chunk(src, test_mode=self.test_mode), job=None,
                )
            except Exception as e:  # stream dropped / rate-limited / net blip
                print(f"[monitor] {src['name']} stopped: {e}", file=sys.stderr)
            if self.stop.is_set():
                break
            # exponential backoff before restarting the source
            for _ in range(backoff):
                if self.stop.is_set():
                    break
                time.sleep(1)
            backoff = min(backoff * 2, 60)
            if not self.stop.is_set():
                print(f"[monitor] restarting {src['name']}...", file=sys.stderr)

    def start(self):
        for src in self.cfg.get("sources", []):
            t = threading.Thread(target=self._loop, args=(src,), daemon=True)
            t.start()
            self.threads.append(t)
            print(f"[monitor] watching: {src['name']}", file=sys.stderr)

    def shutdown(self):
        self.stop.set()


def main():
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else "sources.yaml"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    store = Store()
    mon = Monitor(cfg, store)
    mon.start()
    print("[monitor] running. Ctrl+C to stop.", file=sys.stderr)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[monitor] stopping...", file=sys.stderr)
        mon.shutdown()
        time.sleep(1)


if __name__ == "__main__":
    main()
