import base64
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer

import app


def create_wav(duration_seconds=4):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(b"\x00\x00" * 24000 * duration_seconds)
    return buffer.getvalue()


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
            self.assertIn(b"TTS Voice Maker", response.read())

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
