"""Inject sample India-market alerts into news.db + alerts.jsonl.

Lets you verify the UI alerts panel and the agent feed INSTANTLY,
without waiting for real news to say something material.

    python test_alerts.py            # adds 3 sample alerts
    python test_alerts.py --clear   # wipes alerts + transcripts

These are TEST fixtures only — delete them (or turn off test_mode
in sources.yaml) before real use.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

DB = os.environ.get("NEWS_DB", "news.db")
JSONL = os.environ.get("NEWS_ALERTS", "alerts.jsonl")


def _now():
    return datetime.now(timezone.utc).isoformat()


SAMPLES = [
    {
        "source": "CNBC",
        "keywords": ["tariff", "trump"],
        "text": "Trump announces fresh tariffs on Indian IT and pharma exports; Nifty IT slips 1.2%.",
        "language": "en", "start": 132.0, "end": 152.0,
        "relevance": {"is_market_relevant": True, "confidence": 0.92,
                       "entities": ["Trump"], "sectors": ["IT", "Pharma"],
                       "sentiment": "negative", "india_link": "tariff on Indian exports",
                       "rationale": "Explicit tariff threat on Indian exports."},
    },
    {
        "source": "ET News",
        "keywords": ["rbi"],
        "text": "RBI holds policy rates; keeps stance accommodative, flags global uncertainty.",
        "language": "en", "start": 300.0, "end": 320.0,
        "relevance": {"is_market_relevant": True, "confidence": 0.9,
                       "entities": ["RBI"], "sectors": ["Banking"],
                       "sentiment": "neutral", "india_link": "rbi",
                       "rationale": "Explicit India/Indian market reference."},
    },
    {
        "source": "NDTV",
        "keywords": ["war"],
        "text": "Ceasefire holds along the border; crude slips, rupee firms vs dollar.",
        "language": "en", "start": 410.0, "end": 430.0,
        "relevance": {"is_market_relevant": True, "confidence": 0.8,
                       "entities": [], "sectors": ["Energy"],
                       "sentiment": "positive", "india_link": "rupee firms",
                       "rationale": "Geopolitical event with India macro link."},
    },
]


def add_samples():
    conn = sqlite3.connect(DB)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS alerts(
               id INTEGER PRIMARY KEY, source TEXT, keywords TEXT,
               text TEXT, start REAL, end REAL, language TEXT, ts TEXT, relevance TEXT)"""
    )
    with open(JSONL, "a", encoding="utf-8") as f:
        for s in SAMPLES:
            row = (s["source"], json.dumps(s["keywords"]), s["text"],
                   s["start"], s["end"], s["language"], _now(),
                   json.dumps(s["relevance"]))
            conn.execute(
                "INSERT INTO alerts(source,keywords,text,start,end,language,ts,relevance) "
                "VALUES(?,?,?,?,?,?,?,?)", row,
            )
            out = {"ts": _now(), **s}
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
    conn.commit()
    conn.close()
    print(f"[test] injected {len(SAMPLES)} sample alerts into {DB} + {JSONL}")


def clear():
    if os.path.exists(DB):
        conn = sqlite3.connect(DB)
        conn.execute("DELETE FROM alerts")
        conn.execute("DELETE FROM transcripts")
        conn.commit()
        conn.close()
    if os.path.exists(JSONL):
        os.remove(JSONL)
    print("[test] cleared alerts + transcripts")


if __name__ == "__main__":
    if "--clear" in sys.argv:
        clear()
    else:
        add_samples()
