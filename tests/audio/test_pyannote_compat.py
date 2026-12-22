"""Speaker embeddings load pyannote.audio 3.x through VoiceStudio's torchaudio adapter."""

import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.casting import embeddings

ROOT = pathlib.Path(__file__).resolve().parents[2]
PINNED = ROOT / "vendor" / "VoiceStudio"


def torchaudio_without_legacy_names():
    """A torchaudio as 2.9 and later look to pyannote: no info, AudioMetaData or backends list."""
    module = types.ModuleType("torchaudio")
    module.__version__ = "2.10.0"
    module.load = lambda *args, **kwargs: None
    return module


class PyannoteCompatTests(unittest.TestCase):
    @unittest.skipUnless(
        (PINNED / "backend" / "services" / "pyannote_audio_compat.py").is_file(),
        "VoiceStudio submodule not checked out",
    )
    def test_the_pinned_backend_adapter_restores_what_pyannote_imports(self):
        fake = torchaudio_without_legacy_names()
        with patch.dict(sys.modules, {"torchaudio": fake}):
            self.assertTrue(embeddings.pyannote_compat(PINNED))
        for name in embeddings.PYANNOTE_TORCHAUDIO:
            self.assertTrue(hasattr(fake, name), name)
        self.assertEqual(fake.list_audio_backends(), ["soundfile"])

    def test_a_torchaudio_that_still_has_them_is_left_alone(self):
        fake = torchaudio_without_legacy_names()
        for name in embeddings.PYANNOTE_TORCHAUDIO:
            setattr(fake, name, object())
        with patch.dict(sys.modules, {"torchaudio": fake}):
            # No checkout is read: the directory doesn't exist.
            self.assertFalse(embeddings.pyannote_compat(pathlib.Path("no-such-voicestudio")))

    def test_a_checkout_without_the_adapter_says_to_update_it(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(sys.modules, {"torchaudio": torchaudio_without_legacy_names()}):
                with self.assertRaises(SystemExit) as raised:
                    embeddings.pyannote_compat(pathlib.Path(directory))
        self.assertIn("update vendor/VoiceStudio", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
