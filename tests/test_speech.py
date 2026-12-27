"""Real models on synthetic speech. Each check is skipped if its files are absent.

tests/run makes the speech with espeak-ng.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from faster_whisper.audio import decode_audio

import engine

ENGINE = Path(engine.__file__)
WHISTLE = Path(os.environ.get("DICTADOCK_WHISTLE", ""))
SPEECH = Path(__file__).resolve().parents[1] / ".build/speech"


def run(*args, store):
    result = subprocess.run([sys.executable, str(ENGINE), *map(str, args)], capture_output=True,
                            text=True, env={**os.environ, "XDG_DATA_HOME": str(store)})
    return json.loads(result.stdout)


@unittest.skipUnless(engine.BASE.is_dir() and (SPEECH / "passage.wav").is_file(), "needs the bundled model and espeak-ng")
class Speech(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        for code in ("en", "pt", "passage"):
            sound = decode_audio(str(SPEECH / f"{code}.wav"), sampling_rate=engine.RATE)
            (cls.root / f"{code}.pcm").write_bytes((sound * 32767).astype("<i2").tobytes())

    def test_bundled_model_in_both_languages(self):
        with ThreadPoolExecutor(2) as pool:
            english, portuguese = pool.map(
                lambda code: run("transcribe", engine.BASE, self.root / f"{code}.pcm", code,
                                 store=self.root)["result"].lower(), ("en", "pt"))
        self.assertIn("offline voice keyboard", english)
        self.assertIn("meu celular está no ônibus", portuguese)

    def test_imported_whisper_folder_works(self):
        key = run("import", engine.BASE, store=self.root)["result"]
        text = run("transcribe", self.root / "dictadock/models" / key, self.root / "en.pcm", "en",
                   store=self.root)["result"]
        self.assertIn("voice keyboard", text.lower())

    @unittest.skipUnless(WHISTLE.is_file(), "set DICTADOCK_WHISTLE")
    def test_imported_whistle_handles_ten_minutes(self):
        key = run("import", WHISTLE, store=self.root)["result"]
        model = self.root / "dictadock/models" / key
        # Varied text matters: the model folds one sentence repeated over and
        # over into fewer copies, which looks like lost audio.
        passage = (self.root / "passage.pcm").read_bytes()
        size = 600 * engine.RATE * 2
        long = self.root / "long.pcm"
        long.write_bytes((passage * (size // len(passage) + 1))[:size])
        spoken = len((Path(__file__).parent / "passage.txt").read_text().split()) * size / len(passage)
        text = run("transcribe", model, long, "en", store=self.root)["result"]
        self.assertAlmostEqual(len(text.split()) / spoken, 1, delta=0.05)



if __name__ == "__main__":
    unittest.main()
