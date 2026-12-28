#!/usr/bin/env python3
"""Run the local-only TTS Voice Maker web GUI."""

from __future__ import annotations

import base64
import binascii
import ctypes
import io
import json
import os
import platform
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


HOST = "127.0.0.1"
PORT = 8765
MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
MAX_REQUEST_SIZE = 28 * 1024 * 1024
MAX_TEXT_LENGTH = 500
SUPPORTED_LANGUAGES = {
    "ar", "cs", "de", "en", "es", "fr", "it", "nl", "pl", "pt", "ru", "tr", "zh-cn"
}
model = None
model_lock = threading.Lock()
synthesis_lock = threading.Lock()


def prepare_macos_ffmpeg() -> None:
    """Load an installed Homebrew FFmpeg library before TorchCodec initializes."""
    if platform.system() != "Darwin":
        return
    prefixes = (Path("/opt/homebrew/opt"), Path("/usr/local/opt"))
    for prefix in prefixes:
        for formula in ("ffmpeg", "ffmpeg@9", "ffmpeg@8", "ffmpeg@7"):
            libraries = list((prefix / formula / "lib").glob("libavutil.*.dylib"))
            if libraries:
                # TorchCodec looks for these dylibs by soname; make FFmpeg's
                # libraries visible to its dynamic loader before it initializes.
                library = min(libraries, key=lambda path: len(path.name))
                ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
                return


def load_model():
    """Load XTTS once and reuse it for subsequent synthesis requests."""
    global model
    with model_lock:
        if model is None:
            prepare_macos_ffmpeg()
            from TTS.api import TTS

            # Use Apple's Metal backend when available; fall back to CPU otherwise.
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"
            model = TTS(model_name=MODEL_NAME, progress_bar=False).to(device)
    return model


def validate_wav(sample: bytes) -> None:
    """Reject unsupported or excessively long reference samples before inference."""
    try:
        with wave.open(io.BytesIO(sample), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            frame_rate = wav.getframerate()
            frames = wav.getnframes()
            duration = frames / frame_rate if frame_rate else 0
            if (
                wav.getcomptype() != "NONE"
                or channels not in (1, 2)
                or sample_width not in (2, 4)
                or not 16000 <= frame_rate <= 48000
                or not 3 <= duration <= 60
            ):
                raise ValueError(
                    "Próbka musi być nieskompresowanym plikiem WAV (16–48 kHz), "
                    "trwać od 3 do 60 sekund i mieć 1 lub 2 kanały."
                )
    except (wave.Error, EOFError) as error:
        raise ValueError("Nie można odczytać próbki WAV. Wybierz poprawny plik audio.") from error


class RequestHandler(BaseHTTPRequestHandler):
    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        page = (RESOURCE_DIR / "index.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if self.path != "/api/synthesize":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_SIZE:
                self.send_json(413, {"error": "Żądanie jest puste lub przekracza limit 25 MB."})
                return
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError("Nieprawidłowe dane żądania.")
            text = request.get("text", "").strip()
            language = request.get("language")
            sample_b64 = request.get("sample")
            if not isinstance(text, str) or not text or len(text) > MAX_TEXT_LENGTH:
                raise ValueError(f"Wpisz tekst o długości od 1 do {MAX_TEXT_LENGTH} znaków.")
            if not isinstance(language, str) or language not in SUPPORTED_LANGUAGES:
                raise ValueError("Wybierz obsługiwany język.")
            if request.get("consent") is not True:
                raise ValueError("Potwierdź, że masz zgodę na użycie tego głosu.")
            if request.get("license_consent") is not True:
                raise ValueError("Przeczytaj i zaakceptuj warunki licencji modelu XTTS.")
            if not isinstance(sample_b64, str):
                raise ValueError("Nagraj lub wybierz próbkę głosu.")
            sample = base64.b64decode(sample_b64, validate=True)
            if len(sample) > 20 * 1024 * 1024:
                raise ValueError("Próbka przekracza limit 20 MB.")
            validate_wav(sample)
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError, binascii.Error) as error:
            self.send_json(400, {"error": str(error)})
            return

        try:
            with synthesis_lock:
                # The UI collects explicit consent before this model license flag is set.
                os.environ["COQUI_TOS_AGREED"] = "1"
                tts = load_model()
                with tempfile.TemporaryDirectory(prefix="tts-voice-maker-") as directory:
                    reference = Path(directory) / "reference.wav"
                    output = Path(directory) / "narration.wav"
                    reference.write_bytes(sample)
                    tts.tts_to_file(
                        text=text,
                        speaker_wav=str(reference),
                        language=language,
                        file_path=str(output),
                    )
                    audio = output.read_bytes()
        except Exception as error:
            self.send_json(500, {"error": f"Nie udało się wygenerować nagrania: {error}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Content-Disposition", 'attachment; filename="lektor.wav"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(audio)

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}")


def main():
    server = ThreadingHTTPServer((HOST, PORT), RequestHandler)
    print(f"TTS Voice Maker działa lokalnie: http://{HOST}:{PORT}")
    print("Zatrzymaj aplikację, naciskając Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nZamykanie aplikacji.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
