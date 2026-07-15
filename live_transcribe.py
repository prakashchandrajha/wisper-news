import argparse
import subprocess
import sys
import numpy as np
import whisper

FFMPEG = r"C:\Users\acer\AppData\Local\Temp\ffmpeg\ffmpeg-8.1.2-essentials_build\bin\ffmpeg.exe"

WINDOW_SECONDS = 30
SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2  # s16le


def main():
    ap = argparse.ArgumentParser(description="Live-transcribe a YouTube (or any) video/stream to text in real time.")
    ap.add_argument("url", help="YouTube video/stream URL")
    ap.add_argument("--model", default="base", help="whisper model: tiny/base/small/medium/large/turbo")
    ap.add_argument("--window", type=float, default=WINDOW_SECONDS, help="seconds of audio per transcription chunk")
    args = ap.parse_args()

    model = whisper.load_model(args.model)
    print(f"[+] loaded whisper '{args.model}'", file=sys.stderr)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    chunk_bytes = int(args.window * SAMPLE_RATE * BYTES_PER_SAMPLE)

    yt = subprocess.Popen(
        [sys.executable, "-m", "yt_dlp", "-f", "bestaudio/worst",
         "--ffmpeg-location", FFMPEG, "-o", "-", args.url],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    ff = subprocess.Popen(
        [FFMPEG, "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1"],
        stdin=yt.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    yt.stdout.close()

    print("[+] streaming live audio; press Ctrl+C to stop.", file=sys.stderr)

    buf = b""
    try:
        while True:
            data = ff.stdout.read(8192)
            if not data:
                break
            buf += data
            if len(buf) >= chunk_bytes:
                audio = np.frombuffer(buf[:chunk_bytes], dtype=np.int16).astype(np.float32) / 32768.0
                buf = buf[chunk_bytes:]
                result = model.transcribe(audio, fp16=False, verbose=False)
                text = result.get("text", "").strip()
                if text:
                    print(text, flush=True)
    except KeyboardInterrupt:
        print("\n[+] stopping...", file=sys.stderr)
    finally:
        ff.terminate()
        yt.terminate()


if __name__ == "__main__":
    main()
