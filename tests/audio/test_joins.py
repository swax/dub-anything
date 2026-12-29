"""Where two parts of a dub meet the film's own sound runs on, whatever the parts' exports lost or blurred."""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import joins
from dubbing.audio.voice_free import RATE, decode
from dubbing.media import assemble
from dubbing.qa import film as check

LOST = 700  # samples that a part's export lost


def tones(seconds, *pitches, seed=1):
    """A chord that swells, with a little noise: it fits itself at one place only."""
    t = np.arange(round(seconds * RATE)) / RATE
    one = sum(0.04 * np.sin(2 * np.pi * hz * t * (1 + 0.002 * t)) for hz in pitches) * (1 + 0.3 * np.sin(5 * t))
    noise = 0.002 * np.random.default_rng(seed).standard_normal((len(t), 2)).clip(-3, 3)
    return one[:, None] * [1, 0.7] + noise


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class JoinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sound = tones(4, 310, 740, 1130)

    def file(self, name, sound):
        sf.write(self.root / name, sound, RATE, subtype="FLOAT")
        return self.root / name

    def join(self, first, second, lines=((), ()), source=None):
        """Two parts of 2 s put together: their whole sound, and what was said about it."""
        parts = [
            joins.Part(self.file(f"{k}.wav", sound), 2.0 * k, 2.0, list(own), self.root / f"{k}.whole.flac")
            for k, (sound, own) in enumerate(zip((first, second), lines))
        ]
        source = self.file("film.wav", self.sound if source is None else source)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            paths = joins.restore(source, parts)
        out = [np.concatenate([x, np.zeros((2 * RATE - len(x), 2))]) for x in map(decode, paths)]
        return np.concatenate(out), said.getvalue().strip(), [p.suffix for p in paths]

    def test_a_lost_end_and_a_blurred_start_play_the_films_own_sound(self):
        first, second = self.sound[: 2 * RATE - LOST], self.sound[2 * RATE :].copy()
        second[:200] *= np.linspace(0, 1, 200)[:, None]
        broken = np.concatenate([first, np.zeros((LOST, 2)), second])
        around = slice(2 * RATE - RATE // 2, 2 * RATE + RATE // 2)
        self.assertIn("14 ms of silence", check.flaw(broken[around].sum(axis=1), self.sound[around].sum(axis=1))[0])
        out, said, kinds = self.join(first, second)
        np.testing.assert_allclose(out, self.sound, atol=1e-6)
        self.assertEqual(kinds, [".flac", ".flac"])
        self.assertEqual(
            said, "the film's own sound runs on across 1 of 1 joins (1 parts had lost up to 15 ms of their end)"
        )

    def test_only_the_join_changes(self):
        dub = self.sound.copy()
        dub[RATE // 2 : RATE] = tones(0.5, 520, 900, seed=2)  # a line well before the join
        dub[2 * RATE : 2 * RATE + 100] = 0
        out, said, _ = self.join(dub[: 2 * RATE], dub[2 * RATE :], ([{"start": 0.5, "end": 1}], ()))
        far = np.abs(np.arange(4 * RATE) - 2 * RATE) > 0.02 * RATE
        np.testing.assert_allclose(out[far], dub[far], atol=1e-6)
        np.testing.assert_allclose(out[~far], self.sound[~far], atol=1e-6)
        self.assertEqual(said, "the film's own sound runs on across 1 of 1 joins")

    def test_the_film_is_laid_in_step_and_as_loud_as_the_parts(self):
        """A Matroska source rounds its times to 1 ms, and a mix may be softer than the film."""
        source = np.concatenate([0.5 * np.ones((37, 2)) * self.sound[:1], self.sound[:-37]]) / 0.8
        dub = self.sound.copy()
        dub[2 * RATE - LOST : 2 * RATE] = 0
        out, _, _ = self.join(dub[: 2 * RATE - LOST], dub[2 * RATE :], source=source)
        np.testing.assert_allclose(out, self.sound, atol=1e-3)

    def test_sound_read_from_the_middle_of_a_film_keeps_its_place(self):
        """Read from a keyframe on, this one lacks the sound's packet around it, and so its first 72 ms."""
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x36:rate=25:duration=4",
                        "-i", str(self.file("film.wav", self.sound)), "-c:v", "mpeg4", "-g", "25", "-c:a", "flac",
                        "-frame_size", "4608", str(self.root / "film.mkv")], check=True)  # fmt: skip
        sound, lost = joins.piece(self.root / "film.mkv", 3, 0.5)
        self.assertEqual((len(sound), lost), (RATE // 2, 0))
        gone = round(0.072 * RATE)
        self.assertEqual(np.abs(sound[:gone]).max(), 0)
        np.testing.assert_allclose(sound[gone:], self.sound[3 * RATE :][gone : RATE // 2], atol=1e-4)

    def test_a_line_that_reaches_the_join_keeps_the_actor_out(self):
        line = tones(1, 520, 900, seed=2)
        dub = self.sound.copy()
        dub[RATE : 2 * RATE] = line
        first = dub[: 2 * RATE - LOST]
        out, _, _ = self.join(first, dub[2 * RATE :], ([{"start": 1, "end": 2.2}], ()))
        np.testing.assert_allclose(out[: 2 * RATE], np.concatenate([first, np.zeros((LOST, 2))]), atol=1e-6)
        np.testing.assert_allclose(out[2 * RATE :], self.sound[2 * RATE :], atol=1e-6)

    def test_with_lines_on_both_sides_only_a_lost_end_is_filled(self):
        """There is nothing to line the film up by."""
        dub = tones(4, 520, 900, seed=2)
        lines = [{"start": 0.1, "end": 1.95}], [{"start": 0.05, "end": 1.9}]
        gap = slice(round(1.95 * RATE), round(2.05 * RATE))
        dub[gap] = self.sound[gap]
        out, said, kinds = self.join(dub[: 2 * RATE], dub[2 * RATE :], lines)
        np.testing.assert_allclose(out, dub, atol=1e-6)
        self.assertEqual((said, kinds), ("the film's own sound runs on across 0 of 1 joins", [".wav", ".wav"]))
        out, said, _ = self.join(dub[: 2 * RATE - LOST], dub[2 * RATE :], lines)
        np.testing.assert_allclose(out, dub, atol=1e-6)
        self.assertIn("1 of 1 joins (1 parts had lost up to 15 ms", said)

    def test_one_part_or_a_very_short_one_stays_as_it_is(self):
        part = joins.Part(self.file("0.wav", self.sound[:RATE]), 0.0, 1.0, [], self.root / "0.flac")
        short = joins.Part(self.file("1.wav", self.sound[:9600]), 1.0, 0.2, [], self.root / "1.flac")
        film = self.file("film.wav", self.sound)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(joins.restore(film, []), [])
            self.assertEqual(joins.restore(film, [part]), [part.mix])
            self.assertEqual(said.getvalue(), "")
            self.assertEqual(joins.restore(film, [part, short]), [part.mix, short.mix])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class AssemblyTests(unittest.TestCase):
    def test_a_film_put_together_from_its_parts_sounds_like_itself(self):
        """Through the encoder and assembly: three parts, the middle one left in the original."""
        sound = tones(6, 310, 740, 1130)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf.write(root / "film.wav", sound, RATE, subtype="FLOAT")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x36:rate=25:duration=6",
                            "-i", str(root / "film.wav"), "-c:v", "mpeg4", "-c:a", "aac", "-b:a", "256k",
                            str(root / "film.mp4")], check=True)  # fmt: skip
            parts, scripts = [], {}
            for k, lines in enumerate(([{"start": 0.2, "end": 0.8, "voice": "a", "text": "One.", "ja": "一"}], [], [])):
                name = f"sample-0{k + 1}"
                own, mix = root / f"{name}.mp4", root / f"{name}.en.mp4"
                for path, end in ((own, 2 * RATE), (mix, 2 * RATE - LOST)):
                    sf.write(root / "part.wav", sound[2 * RATE * k :][:end], RATE, subtype="FLOAT")
                    subprocess.run(["ffmpeg", "-v", "error", "-i", str(root / "part.wav"), "-c:a", "aac",
                                    "-b:a", "192k", str(path)], check=True)  # fmt: skip
                parts.append({"name": name, "file": str(own), "start": 2.0 * k, "end": 2.0 * (k + 1)})
                scripts[name] = {"lines": lines, "room_tone": []}
            for name, script in scripts.items():
                (root / name).mkdir()
                assemble_json = {"script.json": script, "segments.json": {"video": str(root / f"{name}.mp4")}}
                for file, doc in assemble_json.items():
                    (root / name / file).write_text(json.dumps(doc), encoding="utf-8")
            with (
                mock.patch.object(assemble, "part_dir", lambda name: root / name),
                mock.patch.object(assemble, "out_dir", return_value=root),
                contextlib.redirect_stdout(io.StringIO()) as said,
            ):
                tracks = assemble.collect_tracks(root / "film.mp4", parts, "ja", "en", False)
                self.assertEqual([p.name for p, _ in tracks.audio], [f"{p['name']}.whole.flac" for p in parts])
                self.assertIn("across 2 of 2 joins (1 parts had lost up to 15 ms", said.getvalue())
                args = mock.Mock(sub=[], quicktime_audio=False, voice="actor", encoder="auto")
                assemble.mux(root / "film.mp4", root / "out.mp4", parts, "ja", "en", tracks, [], args)
            out = decode(root / "out.mp4")
        self.assertLess(abs(len(out) - len(sound)), 1024)
        for at in (2 * RATE, 4 * RATE):
            around = slice(at - RATE // 2, at + RATE // 2)
            ours, theirs = (x[around].sum(axis=1) for x in (out, sound))
            self.assertIsNone(check.flaw(ours, theirs))
            self.assertLess(np.abs(out[at - 960 : at + 960] - sound[at - 960 : at + 960]).max(), 0.02)


if __name__ == "__main__":
    unittest.main()
