import base64
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import app
import pymupdf as fitz


def create_wav(duration_seconds=4):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(b"\x00\x00" * 24000 * duration_seconds)
    return buffer.getvalue()


def create_pdf(text):
    document = fitz.open()
    page = document.new_page()
    page.insert_textbox(fitz.Rect(50, 50, 540, 780), text, fontsize=11)
    data = document.tobytes()
    document.close()
    return data


class FakeTTS:
    def __init__(self):
        self.chunks = []

    def tts_to_file(self, *, text, file_path, **kwargs):
        self.chunks.append(text)
        with wave.open(file_path, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(24000)
            audio.writeframes(b"\x00\x00" * (100 + len(text)))


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.RequestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_wav_validation_accepts_supported_sample(self):
        app.validate_wav(create_wav())

    def test_wav_validation_rejects_too_short_sample(self):
        with self.assertRaisesRegex(ValueError, "3 do 60 sekund"):
            app.validate_wav(create_wav(duration_seconds=2))

    def test_gui_is_served(self):
        with urllib.request.urlopen(self.url) as response:
            self.assertEqual(response.status, 200)
            page = response.read()
            self.assertIn(b"TTS Voice Maker", page)
            self.assertIn(b"/api/audiobook", page)

    def test_extract_pdf_text_and_split_long_documents(self):
        text, pages = app.extract_pdf_text(create_pdf("Zdanie do audiobooka. " * 40))
        chunks = app.split_text(text)
        self.assertEqual(pages, 1)
        self.assertIn("Zdanie do audiobooka.", text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(0 < len(chunk) <= app.TTS_CHUNK_LENGTH for chunk in chunks))

    def test_audiobook_endpoint_joins_synthesized_chunks(self):
        pdf = create_pdf("Zdanie do audiobooka. " * 40)
        text, _ = app.extract_pdf_text(pdf)
        expected_chunks = app.split_text(text)
        fake_tts = FakeTTS()
        payload = {
            "language": "pl",
            "sample": base64.b64encode(create_wav()).decode("ascii"),
            "pdf": base64.b64encode(pdf).decode("ascii"),
            "consent": True,
            "license_consent": True,
        }
        request = urllib.request.Request(
            f"{self.url}/api/audiobook",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with patch.object(app, "load_model", return_value=fake_tts):
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("audiobook.wav", response.headers["Content-Disposition"])
                with wave.open(io.BytesIO(response.read()), "rb") as result:
                    self.assertEqual(
                        result.getnframes(),
                        sum(100 + len(chunk) for chunk in expected_chunks),
                    )
        self.assertEqual(fake_tts.chunks, expected_chunks)

    def test_audiobook_rejects_pdf_without_extractable_text(self):
        pdf = create_pdf("")
        payload = {
            "language": "pl",
            "sample": base64.b64encode(create_wav()).decode("ascii"),
            "pdf": base64.b64encode(pdf).decode("ascii"),
            "consent": True,
            "license_consent": True,
        }
        request = urllib.request.Request(
            f"{self.url}/api/audiobook",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with patch.object(app, "load_model") as load_model:
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request)
        self.assertEqual(raised.exception.code, 400)
        self.assertIn("OCR", raised.exception.read().decode("utf-8"))
        load_model.assert_not_called()

    def test_existing_text_endpoint_still_generates_one_wav(self):
        fake_tts = FakeTTS()
        payload = {
            "text": "Zwykły tekst lektora.",
            "language": "pl",
            "sample": base64.b64encode(create_wav()).decode("ascii"),
            "consent": True,
            "license_consent": True,
        }
        request = urllib.request.Request(
            f"{self.url}/api/synthesize",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with patch.object(app, "load_model", return_value=fake_tts):
            with urllib.request.urlopen(request) as response:
                self.assertIn("lektor.wav", response.headers["Content-Disposition"])
                with wave.open(io.BytesIO(response.read()), "rb") as result:
                    self.assertEqual(result.getnframes(), 100 + len(payload["text"]))
        self.assertEqual(fake_tts.chunks, [payload["text"]])

    def test_synthesis_requires_model_license_consent(self):
        payload = {
            "text": "Test",
            "language": "pl",
            "sample": base64.b64encode(create_wav()).decode("ascii"),
            "consent": True,
        }
        request = urllib.request.Request(
            f"{self.url}/api/synthesize",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request)
        self.assertEqual(raised.exception.code, 400)
        self.assertIn("licencji", raised.exception.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
