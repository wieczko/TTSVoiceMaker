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
import re
import secrets
import sys
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


HOST = "127.0.0.1"
PORT = 8765
MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
MAX_REQUEST_SIZE = 300 * 1024 * 1024
MAX_SAMPLE_SIZE = 200 * 1024 * 1024
MAX_PDF_SIZE = 20 * 1024 * 1024
MAX_TEXT_LENGTH = 500
MAX_PDF_PAGES = 500
MAX_PDF_TEXT_LENGTH = 100_000
TTS_CHUNK_LENGTH = 400
SUPPORTED_LANGUAGES = {
    "ar", "cs", "de", "en", "es", "fr", "it", "nl", "pl", "pt", "ru", "tr", "zh-cn"
}
model = None
model_lock = threading.Lock()
synthesis_lock = threading.Lock()
jobs_lock = threading.Lock()
audiobook_jobs = {}
MAX_ACTIVE_AUDIOBOOKS = 2
JOB_TTL_SECONDS = 3600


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


def extract_pdf_text(pdf_data: bytes) -> tuple[str, int]:
    """Extract bounded, selectable text from a PDF without retaining the document."""
    import pymupdf as fitz

    try:
        with fitz.open(stream=pdf_data, filetype="pdf") as document:
            if document.is_encrypted:
                raise ValueError("PDF jest chroniony hasłem. Zapisz odblokowaną kopię i spróbuj ponownie.")
            if not 1 <= document.page_count <= MAX_PDF_PAGES:
                raise ValueError(f"PDF musi zawierać od 1 do {MAX_PDF_PAGES} stron.")

            page_text = []
            total_chars = 0
            for page in document:
                extracted = page.get_text("text", sort=True)
                total_chars += len(extracted)
                if total_chars > MAX_PDF_TEXT_LENGTH:
                    raise ValueError(
                        f"Dokument zawiera za dużo tekstu (limit {MAX_PDF_TEXT_LENGTH:,} znaków). "
                        "Podziel PDF na mniejsze części."
                    )
                page_text.append(extracted)
    except (fitz.FileDataError, fitz.EmptyFileError) as error:
        raise ValueError("Nie można odczytać PDF. Wybierz poprawny, nieuszkodzony plik.") from error

    text = "\n\n".join(page_text)
    text = re.sub(r"(?<=[^\W\d_])-\s*\n(?=[^\W\d_])", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[ \t]*\n[ \t]*", " ", text)
    text = re.sub(r" {2,}", " ", text).strip()
    if not text:
        raise ValueError("PDF nie zawiera zaznaczalnego tekstu. Zeskanowane strony wymagają OCR.")
    return text, len(page_text)


def split_text(text: str, max_length: int = TTS_CHUNK_LENGTH) -> list[str]:
    """Split document text into sentence-aware chunks supported by XTTS."""
    chunks = []
    current = ""
    for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text):
        words = sentence.split()
        for word in words:
            while len(word) > max_length:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(word[:max_length])
                word = word[max_length:]
            if not word:
                continue
            candidate = f"{current} {word}".strip()
            if len(candidate) > max_length and current:
                chunks.append(current)
                current = word
            else:
                current = candidate
    if current:
        chunks.append(current)
    return chunks


def synthesize_wav(
    tts,
    sample: bytes,
    texts: list[str],
    language: str,
    directory: Path,
    on_progress=None,
) -> bytes:
    """Synthesize chunks to temporary WAVs, then join them into one audiobook."""
    reference = directory / "reference.wav"
    reference.write_bytes(sample)
    audio_parts = []
    for index, text in enumerate(texts):
        output = directory / f"part-{index:04d}.wav"
        tts.tts_to_file(
            text=text,
            speaker_wav=str(reference),
            language=language,
            file_path=str(output),
        )
        audio_parts.append(output)
        if on_progress is not None:
            on_progress(index + 1)

    combined = directory / "combined.wav"
    with wave.open(str(audio_parts[0]), "rb") as first_part:
        params = first_part.getparams()
        with wave.open(str(combined), "wb") as result:
            result.setparams(params)
            result.writeframes(first_part.readframes(first_part.getnframes()))
            for part in audio_parts[1:]:
                with wave.open(str(part), "rb") as audio:
                    part_params = audio.getparams()
                    first_format = (params[0], params[1], params[2], params[4], params[5])
                    part_format = (
                        part_params[0],
                        part_params[1],
                        part_params[2],
                        part_params[4],
                        part_params[5],
                    )
                    if part_format != first_format:
                        raise RuntimeError("Fragmenty syntezy mają niezgodne parametry audio.")
                    result.writeframes(audio.readframes(audio.getnframes()))
    return combined.read_bytes()


def run_audiobook_job(job_id: str, sample: bytes, texts: list[str], language: str) -> None:
    """Generate an audiobook off the request thread and publish per-chunk progress."""
    with jobs_lock:
        audiobook_jobs[job_id]["state"] = "processing"
        audiobook_jobs[job_id]["updated_at"] = time.monotonic()

    try:
        with synthesis_lock:
            os.environ["COQUI_TOS_AGREED"] = "1"
            tts = load_model()
            with tempfile.TemporaryDirectory(prefix="tts-voice-maker-") as directory:
                audio = synthesize_wav(
                    tts,
                    sample,
                    texts,
                    language,
                    Path(directory),
                    on_progress=lambda completed: update_job_progress(job_id, completed),
                )
    except Exception as error:
        with jobs_lock:
            audiobook_jobs[job_id].update(
                state="failed",
                error=f"Nie udało się wygenerować audiobooka: {error}",
                updated_at=time.monotonic(),
            )
        return

    with jobs_lock:
        audiobook_jobs[job_id].update(
            state="completed",
            audio=audio,
            completed=len(texts),
            updated_at=time.monotonic(),
        )


def update_job_progress(job_id: str, completed: int) -> None:
    with jobs_lock:
        audiobook_jobs[job_id].update(
            completed=completed,
            updated_at=time.monotonic(),
        )


def cleanup_old_jobs() -> None:
    cutoff = time.monotonic() - JOB_TTL_SECONDS
    with jobs_lock:
        expired = [
            job_id
            for job_id, job in audiobook_jobs.items()
            if job["updated_at"] < cutoff and job["state"] in ("completed", "failed")
        ]
        for job_id in expired:
            del audiobook_jobs[job_id]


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
        if self.path.startswith("/api/audiobook/"):
            self.handle_audiobook_status()
            return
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

    def handle_audiobook_status(self) -> None:
        parts = urlsplit(self.path).path.strip("/").split("/")
        if len(parts) not in (3, 4) or parts[:2] != ["api", "audiobook"]:
            self.send_error(404)
            return
        cleanup_old_jobs()
        job_id = parts[2]
        if parts[3:] == ["download"]:
            with jobs_lock:
                job = audiobook_jobs.get(job_id)
                if job is None:
                    self.send_json(404, {"error": "Nie znaleziono zadania audiobooka."})
                    return
                if job["state"] != "completed":
                    self.send_json(409, {"error": "Audiobook nie jest jeszcze gotowy."})
                    return
                audio = job["audio"]
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio)))
            self.send_header("Content-Disposition", 'attachment; filename="audiobook.wav"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(audio)
            return
        if len(parts) != 3:
            self.send_error(404)
            return
        with jobs_lock:
            job = audiobook_jobs.get(job_id)
            if job is None:
                self.send_json(404, {"error": "Nie znaleziono zadania audiobooka."})
                return
            completed = job["completed"]
            total = job["total"]
            payload = {
                "id": job_id,
                "state": job["state"],
                "completed": completed,
                "total": total,
                "percent": round(completed * 100 / total) if total else 0,
            }
            if job["state"] == "failed":
                payload["error"] = job["error"]
        self.send_json(200, payload)

    def do_POST(self):
        if self.path not in ("/api/synthesize", "/api/audiobook"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_SIZE:
                self.send_json(413, {"error": "Żądanie jest puste lub przekracza limit 300 MB."})
                return
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError("Nieprawidłowe dane żądania.")
            language = request.get("language")
            sample_b64 = request.get("sample")
            if not isinstance(language, str) or language not in SUPPORTED_LANGUAGES:
                raise ValueError("Wybierz obsługiwany język.")
            if request.get("consent") is not True:
                raise ValueError("Potwierdź, że masz zgodę na użycie tego głosu.")
            if request.get("license_consent") is not True:
                raise ValueError("Przeczytaj i zaakceptuj warunki licencji modelu XTTS.")
            if not isinstance(sample_b64, str):
                raise ValueError("Nagraj lub wybierz próbkę głosu.")
            sample = base64.b64decode(sample_b64, validate=True)
            if len(sample) > MAX_SAMPLE_SIZE:
                raise ValueError("Próbka przekracza limit 200 MB.")
            validate_wav(sample)
            if self.path == "/api/audiobook":
                pdf_b64 = request.get("pdf")
                if not isinstance(pdf_b64, str):
                    raise ValueError("Wybierz plik PDF.")
                pdf_data = base64.b64decode(pdf_b64, validate=True)
                if len(pdf_data) > MAX_PDF_SIZE:
                    raise ValueError("Plik PDF przekracza limit 20 MB.")
                text, _ = extract_pdf_text(pdf_data)
                texts = split_text(text)
                if not texts:
                    raise ValueError("PDF nie zawiera tekstu do przeczytania.")
            else:
                text = request.get("text", "")
                if not isinstance(text, str):
                    raise ValueError("Wpisz tekst do przeczytania.")
                text = text.strip()
                if not text or len(text) > MAX_TEXT_LENGTH:
                    raise ValueError(f"Wpisz tekst o długości od 1 do {MAX_TEXT_LENGTH} znaków.")
                texts = [text]
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError, binascii.Error) as error:
            self.send_json(400, {"error": str(error)})
            return

        if self.path == "/api/audiobook":
            cleanup_old_jobs()
            with jobs_lock:
                active_jobs = sum(
                    job["state"] in ("queued", "processing")
                    for job in audiobook_jobs.values()
                )
                if active_jobs >= MAX_ACTIVE_AUDIOBOOKS:
                    self.send_json(429, {"error": "Za dużo audiobooków jest już w kolejce. Spróbuj za chwilę."})
                    return
                job_id = secrets.token_urlsafe(18)
                audiobook_jobs[job_id] = {
                    "state": "queued",
                    "completed": 0,
                    "total": len(texts),
                    "updated_at": time.monotonic(),
                }
            threading.Thread(
                target=run_audiobook_job,
                args=(job_id, sample, texts, language),
                daemon=True,
                name=f"audiobook-{job_id}",
            ).start()
            self.send_json(
                202,
                {
                    "id": job_id,
                    "state": "queued",
                    "total": len(texts),
                },
            )
            return

        try:
            with synthesis_lock:
                # The UI collects explicit consent before this model license flag is set.
                os.environ["COQUI_TOS_AGREED"] = "1"
                tts = load_model()
                with tempfile.TemporaryDirectory(prefix="tts-voice-maker-") as directory:
                    audio = synthesize_wav(tts, sample, texts, language, Path(directory))
        except Exception as error:
            self.send_json(500, {"error": f"Nie udało się wygenerować nagrania: {error}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        filename = "audiobook.wav" if self.path == "/api/audiobook" else "lektor.wav"
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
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
