"""Audio splitting and import rules. No speech model is loaded here."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

import engine


class Windows(unittest.TestCase):
    def samples(self, count):
        return np.random.default_rng(1).integers(-9000, 9000, count, dtype="<i2")

    def test_long_audio_is_split_without_losing_or_repeating_samples(self):
        audio = self.samples(engine.CHUNK * 3 + 777)
        parts = list(engine.windows(io.BytesIO(audio.tobytes())))
        self.assertGreater(len(parts), 3)
        self.assertTrue(all(len(part) <= engine.CHUNK for part in parts))
        joined = (np.concatenate(parts) * 32768).astype("<i2")
        np.testing.assert_array_equal(joined, audio)

    def test_cut_lands_in_the_pause(self):
        audio = self.samples(engine.CHUNK + engine.RATE)
        pause = engine.CHUNK - engine.RATE
        audio[pause:pause + 3200] = 0
        first = next(engine.windows(io.BytesIO(audio.tobytes())))
        self.assertTrue(pause <= len(first) <= pause + 3200)

    def test_half_sample_at_the_end_is_ignored(self):
        parts = list(engine.windows(io.BytesIO(self.samples(500).tobytes() + b"x")))
        self.assertEqual([len(part) for part in parts], [500])

    def test_empty_recording(self):
        self.assertEqual(list(engine.windows(io.BytesIO(b""))), [])
        self.assertEqual(list(engine.windows(io.BytesIO(b"x"))), [])


class Transcribe(unittest.TestCase):
    def test_silence_never_reaches_the_model(self):
        model = mock.Mock(languages=["en"])
        silence = io.BytesIO(bytes(2 * engine.RATE * 60))
        self.assertEqual(engine.transcribe(model, silence, "en"), "")
        model.decode.assert_not_called()

    def test_unsupported_language(self):
        with self.assertRaisesRegex(ValueError, "supported language"):
            engine.transcribe(mock.Mock(languages=["en"]), io.BytesIO(b""), "pt")


class Import(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.models = self.root / "store"
        patch = mock.patch.object(engine, "MODELS", self.models)
        patch.start()
        self.addCleanup(patch.stop)

    def cache_entry(self):
        """The layout huggingface_hub writes: snapshots link into blobs."""
        entry = self.root / "models--Systran--faster-whisper-tiny"
        snapshot = entry / "snapshots/abc"
        snapshot.mkdir(parents=True)
        (entry / "blobs").mkdir()
        for name in ("model.bin", "config.json", "tokenizer.json"):
            (entry / "blobs" / name).write_text(name)
            (snapshot / name).symlink_to(f"../../blobs/{name}")
        return entry

    def test_hugging_face_cache_entry_and_its_snapshot(self):
        entry = self.cache_entry()
        for source in (entry, entry / "snapshots/abc"):
            with mock.patch.object(engine, "load", return_value=mock.Mock(languages=["en"])):
                key = engine.import_model(source)
            copied = self.models / key / "model.bin"
            self.assertFalse(copied.is_symlink())
            self.assertEqual(copied.read_text(), "model.bin")
        info = [path.read_text() for path in self.models.glob("*/info.json")]
        self.assertTrue(any('"faster-whisper-tiny"' in text for text in info))

    def test_links_leading_nowhere_explain_what_to_choose(self):
        snapshot = self.root / "abc"
        snapshot.mkdir()
        (snapshot / "model.bin").symlink_to("../../blobs/missing")
        with self.assertRaisesRegex(ValueError, "models--"):
            engine.import_model(snapshot)

    def test_rejected_imports_leave_nothing_behind(self):
        empty = self.root / "empty"
        empty.mkdir()
        broken = self.root / "broken.cact"
        broken.write_bytes(b"nope")
        other = self.root / "notes.txt"
        other.write_text("hello")
        for source in (empty, broken, other):
            with self.assertRaises(ValueError):
                engine.import_model(source)
        self.assertEqual(list(self.models.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
