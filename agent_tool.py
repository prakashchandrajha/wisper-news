import argparse
import json
import sys

from server import transcribe_blocking


def main():
    ap = argparse.ArgumentParser(
        description="Transcribe a YouTube/video URL to JSON. Designed for agent use."
    )
    ap.add_argument("url", help="YouTube or direct video/audio URL")
    ap.add_argument("--model", default="base", help="tiny/base/small/medium/large/turbo")
    ap.add_argument("--window", type=float, default=20, help="seconds of audio per chunk")
    ap.add_argument("--language", default=None, help="force language code, e.g. hi/en (default: auto-detect)")
    ap.add_argument("--translate", action="store_true", help="translate output to English")
    ap.add_argument("--max-seconds", type=float, default=0, help="stop after N seconds of audio (0 = full)")
    ap.add_argument("--keyword", action="append", default=[], help="alert keyword (repeatable), e.g. --keyword buy")
    ap.add_argument("--webhook", default=None, help="URL to POST alerts to when a keyword is detected")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    keywords = args.keyword or None
    result = transcribe_blocking(
        args.url, args.model, args.window, args.language, args.translate,
        args.max_seconds, keywords, args.webhook,
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
