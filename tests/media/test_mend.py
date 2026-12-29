"""A film delivered with flaws where its parts meet is mended in place: a few packets change, nothing else does."""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.media import aac, mend
from dubbing.qa import film

RATE, SAMPLES = aac.RATE, aac.SAMPLES
LOST = 600  # samples a part's export lost
OFF = 24  # samples by which the original plays earlier than in the dub
LINES = [[(1, 2)], [(4, 5.5)], [(1, 2)], [(1, 2)]]  # of each part
ENDS = (5.5, 11, 16, 21)
# The first two parts lost their ends, and in the second a line plays there. The third lost 1 ms.
FLAWS = (
    r"0:00:05\.5: 1[1-3] ms of silence where sample-01 meets sample-02, in sound at -\d+ dBFS: \d packets",
    r"0:00:11\.0: 1[1-3] ms of silence where sample-02 meets sample-03, in sound at -\d+ dBFS: left, a line plays there",
    r"0:00:16\.0: a click where sample-03 meets sample-04, in sound at -\d+ dBFS: \d packets",
)
HAS_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def tones(seconds, *pitches):
    """A chord that swells, with a little noise: the encoder keeps it well, and it fits itself at one place only."""
    t = np.arange(round(seconds * RATE)) / RATE
    one = sum(0.04 * np.sin(2 * np.pi * hz * t * (1 + 0.002 * t)) for hz in pitches) * (1 + 0.3 * np.sin(5 * t))
    noise = 0.002 * np.random.default_rng(1).standard_normal((len(t), 2)).clip(-3, 3)
    return one[:, None] * [1, 0.7] + noise


def ffmpeg(*args):
    cmd = ["ffmpeg", "-v", "error", *map(str, args)]
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True).stdout


@unittest.skipUnless(HAS_FFMPEG, "needs ffmpeg")
class PacketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sound = tones(1, 310, 740, 1130)
        cls.packets = aac.encode(cls.sound, [96])[96]

    def test_a_packets_place_is_that_of_its_samples(self):
        self.assertEqual(aac.split(aac.adts(self.packets)), self.packets)
        out = aac.decode(self.packets)
        self.assertLess(np.abs(out[SAMPLES : 40 * SAMPLES] - self.sound[SAMPLES : 40 * SAMPLES]).max(), 0.03)
        with self.assertRaisesRegex(ValueError, "single AAC packets"):
            aac.split(b"something else")

    def test_a_filled_packet_sounds_the_same_at_any_size(self):
        plain = aac.decode(self.packets)
        for more in (*range(20), 134, 135, 136, 290, 700):
            longer = [aac.filled(p, len(p) + more) for p in self.packets]
            self.assertEqual([len(p) for p in longer], [len(p) + more for p in self.packets])
            np.testing.assert_array_equal(aac.decode(longer), plain, f"{more} bytes more")
        self.assertIsNone(aac.filled(self.packets[5], len(self.packets[5]) - 2))

    def test_the_encoders_name_does_not_hide_a_packets_window(self):
        packet = self.packets[9]
        self.assertEqual(aac.window(packet)[0], 0)  # one long window
        for name in ("Lavc", "Lavc62.28.100 and more"):
            size = min(len(name), 15)
            count = f"{size:04b}" + (f"{len(name) - 14:08b}" if size == 15 else "")
            said = aac.FILL + count + aac.bits(name.encode()) + aac.bits(packet)
            said += "0" * (-len(said) % 8)
            self.assertEqual(aac.window(int(said, 2).to_bytes(len(said) // 8, "big")), aac.window(packet))
        with self.assertRaisesRegex(ValueError, "pair of channels"):
            aac.window(b"\x01\x40\x22")


class MatroskaTests(unittest.TestCase):
    def test_elements_are_walked_by_their_sizes(self):
        data = b"\xec\x82ab" + b"\x1f\x43\xb6\x75\x40\x03xyz"
        self.assertEqual(list(mend.elements(data, 0, len(data))), [(0xEC, 2, 4), (mend.CLUSTER, 10, 13)])
        for other in (b"\x00\x00\x00\x18ftyp", b"\xec\x85ab"):
            with self.assertRaisesRegex(ValueError, "damaged"):
                list(mend.elements(other, 0, len(other)))


@unittest.skipUnless(HAS_FFMPEG, "needs ffmpeg")
class MendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        starts = (0, *ENDS)
        parts = [{"name": f"sample-0{i + 1}", "start": a, "end": b} for i, (a, b) in enumerate(zip(starts, ENDS))]
        files = {"job.json": {"slug": "sample"}, "bulk/split/parts.json": {"parts": parts}}
        whole = tones(ENDS[-1] + OFF / RATE, 310, 740, 1130, 2370)
        cls.sound = whole[:-OFF].copy()
        for i, (start, windows) in enumerate(zip(starts, LINES), 1):
            script = [{"start": a, "end": b, "voice": "ann", "text": "Hello."} for a, b in windows]
            files[f"parts/0{i}/script.json"] = {"lines": script}
            for a, b in windows:  # somebody else speaks, and stops a little early
                voice = tones(b - a - 0.05, 520, 910)
                cls.sound[round((start + a) * RATE) :][: len(voice)] = voice
        for name, content in files.items():
            (cls.root / name).parent.mkdir(parents=True, exist_ok=True)
            (cls.root / name).write_text(json.dumps(content), encoding="utf-8")
        dub = cls.sound.copy()
        for end, lost in zip(ENDS, (LOST, LOST, 48)):
            dub[round(end * RATE) - lost : round(end * RATE)] = 0
        for name, sound in (("dub", dub), ("original", whole[OFF:])):
            sf.write(cls.root / f"{name}.wav", sound, RATE, subtype="FLOAT")
        # The file allows for the encoder's lead-in, or the rest of the film starts that much later, as older versions
        # of ffmpeg write it.
        cls.films = []
        for name, kind, late in (("allowed", "m4a", 0), ("later", "aac", SAMPLES / RATE)):
            ffmpeg("-i", cls.root / "dub.wav", "-b:a", "192k", cls.root / f"dub.{kind}")
            cls.films.append(cls.root / f"{name} (dubbed).mkv")
            ffmpeg("-itsoffset", late, "-f", "lavfi", "-i", f"testsrc=s=64x36:r=10:d={ENDS[-1]}",
                   "-i", cls.root / f"dub.{kind}", "-itsoffset", late, "-i", cls.root / "original.wav",
                   "-map", "0", "-map", "1", "-map", "2", "-c:v", "mpeg4", "-c:a:0", "copy", "-c:a:1", "flac",
                   "-metadata", "DUB_VOICE_MODES=actor", cls.films[-1])  # fmt: skip

    def mend(self, *args):
        """What the command says about a film."""
        said = io.StringIO()
        argv = ["mend", *map(str, args)]
        with contextlib.redirect_stdout(said), mock.patch.object(sys, "argv", argv):
            mend.main()
        return said.getvalue()

    def test_the_flaws_go_and_nothing_else_changes(self):
        for path in self.films:
            with self.subTest(path.stem):
                self.mends(path, path.with_suffix(".mended.mkv"))

    def mends(self, path, out):
        before = path.read_bytes()
        said = self.mend(path, self.root, "--out", out).splitlines()
        for line, flaw in zip(said[1:4], FLAWS):
            self.assertRegex(line, f"^{flaw}$")
        self.assertIn("flaws at 3 of 3 joins", said[4])
        self.assertEqual(path.read_bytes(), before)

        found, _ = film.check(path, self.root)
        self.assertEqual([message[:9] for message in found], ["0:00:05.5", "0:00:11.0", "0:00:16.0"])
        found, rest = film.check(out, self.root)
        self.assertEqual([message[:9] for message in found], ["0:00:11.0"])
        self.assertRegex(rest, r"within 0\.\d ms of the original in 4 parts; 2 clean joins")

        after = out.read_bytes()
        self.assertEqual(len(after), len(before))
        said = [ffmpeg("-i", p, "-map", "0", "-c", "copy", "-f", "streamhash", "-") for p in (path, out)]
        streams = [[line for line in hashes.splitlines() if line[0] != "#"] for hashes in said]
        self.assertEqual([a == b for a, b in zip(*streams)], [True, False, True])
        packets, begin = mend.places(path, before, 0)
        self.assertEqual(mend.places(out, after, 0), (packets, begin))
        changed = [k for k, (at, size) in enumerate(packets) if before[at : at + size] != after[at : at + size]]
        self.assertLess(len(changed), 17)
        joins = [end * RATE / SAMPLES + 1 for end in (5.5, 16)]
        self.assertTrue(all(min(abs(k - join) for join in joins) < 9 for k in changed), changed)
        names = {k for k, (at, _) in enumerate(packets) if before[at] >> 5 == int(aac.FILL, 2)}
        self.assertTrue(names & {changed[0] - 1, *changed})  # one that opens with the encoder's name lies there

        sums = list(mend.checksums(before))
        self.assertEqual(list(mend.checksums(after)), sums)
        for data in (before, after):
            for stored, first, end in sums:
                self.assertEqual(int.from_bytes(data[stored : stored + 4], "little"), zlib.crc32(data[first:end]))
        self.assertTrue(any(before[at : at + 4] != after[at : at + 4] for at, _, _ in sums))

        for data, least, most in ((before, 0.05, 1), (after, 0, 0.02)):
            sound = aac.decode([data[at : at + size] for at, size in packets])[SAMPLES:]
            for join in (5.5, 16):
                near = slice(round(join * RATE) - 2000, round(join * RATE) + 1000)
                miss = np.abs(sound[near] - self.sound[near]).max()
                self.assertTrue(least <= miss <= most, (join, miss))
        self.assertIn("flaws at 1 of 3 joins, 0 packets", self.mend(out, self.root))  # the line's is all that is left

    def test_without_out_nothing_is_written_and_a_file_is_never_replaced(self):
        path = self.films[0]
        files, before = sorted(self.root.iterdir()), path.read_bytes()
        self.assertIn("packets to exchange", self.mend(path, self.root))
        self.assertEqual(sorted(self.root.iterdir()), files)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as said:
            self.mend(path, self.root, "--out", path)
        self.assertIn("exists already", said.getvalue())
        self.assertEqual(path.read_bytes(), before)

    def test_a_copy_that_fails_does_not_stay(self):
        path, out = self.films[0], self.root / "failed.mkv"
        with mock.patch.object(mend.zlib, "crc32", return_value=1), self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.mend(path, self.root, "--out", out)
        self.assertIn("a checksum in the film is wrong already", said.getvalue())
        self.assertFalse(out.exists())

    def test_a_repair_that_would_not_sound_right_is_left_out(self):
        encode, join = aac.encode, 120 * SAMPLES
        dub, theirs = tones(5, 310, 740, 1130), tones(5, 310, 740, 1130)
        dub[join - LOST : join] = 0
        old, span = encode(dub, [192])[192], (join - LOST, join)
        at, new = mend.mend(old, dub, theirs, join, *span)
        self.assertEqual([len(p) for p in new], [len(p) for p in old[at : at + len(new)]])
        with mock.patch.object(aac, "encode", side_effect=lambda sound, rates: encode(sound / 3, rates)):
            self.assertEqual(mend.mend(old, dub, theirs, join, *span), "the new packets don't keep its sound")
        self.assertIn("doesn't match", mend.mend(old, dub, tones(5, 520, 910), join, *span))
        self.assertRegex(mend.mend(old, dub, theirs, join, join - 10, join), r"^there would still be \d ms of silence$")
        tight = [p if abs(k - 120) > 10 else p[:20] for k, p in enumerate(old)]
        self.assertEqual(mend.mend(tight, dub, theirs, join, *span), "no packets of the same size fit")


if __name__ == "__main__":
    unittest.main()
