"""Timed subtitle placement survives part offsets and layout-only delivery."""

import contextlib
import io
import itertools
import json
import pathlib
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
import unittest
from array import array
from unittest.mock import MagicMock, patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.media import assemble
from dubbing import core
from dubbing.media import deliver, provenance
from dubbing.subtitles import ass


class DeliveryNameTests(unittest.TestCase):
    def test_dubs_drop_only_trailing_technical_labels_and_apply_the_suffix_once(self):
        for stem, title in [
            ("Film (1977) - 作品 (Digital Remaster)", "Film (1977) - 作品"),
            ("Film (4K Restoration) (dubbed)", "Film"),
            ("Film (Digital Restoration)", "Film"),
            ("Film [1080p] (Digitally Remastered) [Blu-ray]", "Film"),
            ("Film (dubbed) (DUBBED)", "Film"),
            ("Film (1990) - 題名(よみ)", "Film (1990) - 題名(よみ)"),
            ("Film (1990) (Director's Cut)", "Film (1990) (Director's Cut)"),
            ("Film (Restoration) - Another Title", "Film (Restoration) - Another Title"),
        ]:
            with self.subTest(stem=stem):
                source = pathlib.Path("movies") / (stem + ".mp4")
                expected = source.with_name(title + " (dubbed).mkv")
                self.assertEqual(deliver.delivered_name(source), expected)
                self.assertEqual(deliver.delivered_name(expected), expected)

    def test_subtitles_keep_the_edition_label(self):
        source = pathlib.Path("Film (4K Remaster).mp4")
        result = deliver.delivered_name(source, deliver.SUBTITLED)
        self.assertEqual(result.name, "Film (4K Remaster) (subtitled).mkv")

    def test_subtitle_delivery_exits_successfully_when_packager_returns_a_path(self):
        with (
            patch.object(sys, "argv", ["media.py", "deliver", "source.mp4", "--subtitles", "part.mkv"]),
            patch.object(deliver, "deliver_subtitles", return_value=pathlib.Path("output.mkv")) as package,
            self.assertRaises(SystemExit) as stopped,
        ):
            runpy.run_path(str(core.HERE / "media.py"), run_name="__main__")
        self.assertIsNone(stopped.exception.code)
        package.assert_called_once_with("source.mp4", pathlib.Path("part.mkv"), ("ja", "en"))


class RoomToneTests(unittest.TestCase):
    def test_default_keeps_the_original_audio_chain(self):
        self.assertEqual(
            assemble.part_audio_chain(2, 4.0, {}),
            "[3:a:0]atrim=duration=4.000,asetpts=PTS-STARTPTS,apad=whole_dur=4.000[a2];",
        )

    def test_refuses_invalid_levels_windows_and_dialogue_sources(self):
        fill = dict(source_start=0, start=2, end=3, gain_db=-6)
        for changes in [
            dict(source_start=-1),
            dict(start=5),
            dict(end=6),
            dict(gain_db=4),
            dict(start=float("nan")),
            dict(source_start="0"),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                assemble.part_audio_chain(0, 4, {"room_tone": [{**fill, **changes}]})
        for key in ("lines", "captions"):
            with self.assertRaisesRegex(ValueError, "overlaps"):
                assemble.part_audio_chain(0, 4, {"room_tone": [fill], key: [dict(start=0.7, end=1.2)]})

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_fill_fades_in_place_and_preserves_dry_level_and_next_cut(self):
        script = {"room_tone": [dict(source_start=0, start=1, end=2, gain_db=-6)]}
        chain = assemble.part_audio_chain(0, 3, script) + assemble.part_audio_chain(1, 1, {})
        chain += "[a0][a1]concat=n=2:v=0:a=1[out]"
        tone = "aevalsrc='if(lt(t,1),0.4,0.1)':s=8000:d=3"
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=1",
                "-f",
                "lavfi",
                "-i",
                tone,
                "-f",
                "lavfi",
                "-i",
                "aevalsrc=0.3:s=8000:d=1",
                "-filter_complex",
                chain,
                "-map",
                "[out]",
                "-f",
                "f32le",
                "-",
            ]
        )
        x = array("f", raw)
        if sys.byteorder == "big":
            x.byteswap()
        self.assertEqual(len(x), 32000)
        for i, target in [(4000, 0.4), (8000, 0.1), (12000, 0.3), (15999, 0.1), (20000, 0.1), (24000, 0.3)]:
            self.assertAlmostEqual(x[i], target, delta=0.002)


class SubtitlePacketChecks(unittest.TestCase):
    def check(self, packets):
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = io.StringIO(packets)
        proc.stderr = io.StringIO("")
        proc.wait.return_value = 0
        with patch.object(deliver.subprocess, "Popen", return_value=proc):
            deliver.verify_subtitle_packets("sample.mkv", {0}, {3})

    def test_late_packets_fail_even_though_the_track_contains_the_cues(self):
        with self.assertRaisesRegex(SystemExit, "10.000s after its video; the source is untouched"):
            self.check("stream_index=0|pts_time=12.2|dts_time=12.0\nstream_index=3|pts_time=2.0|dts_time=2.0\n")

    def test_normal_reordering_and_retained_subtitles_do_not_fail(self):
        self.check(
            "stream_index=0|pts_time=2.2|dts_time=2.0\n"
            "stream_index=3|pts_time=1.9|dts_time=1.9\n"
            "stream_index=4|pts_time=0.0|dts_time=0.0\n"
        )


class AssemblyLayoutTests(unittest.TestCase):
    def test_return_to_original_audio_ignores_previous_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = {"name": "sample-01", "file": str(root / "original.mp4")}
            original = pathlib.Path(part["file"])
            original.touch()
            mix = root / "sample-01.en.mp4"
            mix.touch()
            with patch.object(assemble, "out_dir", return_value=root), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(assemble.part_audio(part, {}, {"lines": [{}]}, "en"), mix)
                self.assertEqual(assemble.part_audio(part, {}, {"lines": []}, "en"), original)

    def test_original_audio_signs_keep_the_job_language_without_prep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = {"name": "sample-01", "file": str(root / "opening.mp4"), "start": 0, "end": 10}
            manifest = root / "videos/sample-parts/parts.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"video": str(root / "source.mp4"), "parts": [part]}), encoding="utf-8")
            base = root / "work/sample-01"
            base.mkdir(parents=True)
            (base / "signs.json").write_text('{"source_lang":"en","target_lang":"es"}', encoding="utf-8")
            script = {
                "lines": [],
                "signs": [{"start": 1, "end": 5, "text": "Bienvenidos", "box": [0.1, 0.1, 0.5, 0.2]}],
            }
            for voice, suffix in (("actor", ""), ("american", ".us")):
                with self.subTest(voice=voice):
                    folder = root / ("work/sample-01" + suffix)
                    folder.mkdir(exist_ok=True)
                    (folder / "script.json").write_text(json.dumps(script), encoding="utf-8")
                    out = root / (voice + ".mkv")
                    with (
                        patch.object(core, "ROOT", root),
                        patch.object(core, "WORK", root / "work"),
                        patch.object(assemble, "out_dir", return_value=root),
                        patch.object(
                            assemble,
                            "probe",
                            return_value={"streams": [{"codec_type": "video", "width": 1280, "height": 720}]},
                        ),
                        patch.object(
                            sys,
                            "argv",
                            ["media.py assemble", "sample", "--subtitles", "--voice", voice, "--out", str(out)],
                        ),
                        contextlib.redirect_stdout(io.StringIO()),
                    ):
                        assemble.main()
                    self.assertIn("Bienvenidos", out.with_suffix(".es.ass").read_text(encoding="utf-8-sig"))
                    self.assertTrue(out.with_suffix(".es.srt").exists())
                    self.assertFalse(out.with_suffix(".en.ass").exists())
                    self.assertFalse((folder / "segments.json").exists())

    def test_offsets_reading_linger_plain_srt_and_stale_styled_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            parts = [{"name": "sample-01", "start": 100, "end": 110}, {"name": "sample-02", "start": 110, "end": 120}]
            manifest = root / "videos/sample-parts/parts.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"video": str(root / "source.mp4"), "parts": parts}), encoding="utf-8")
            for p in parts:
                folder = root / "work" / p["name"]
                folder.mkdir(parents=True)
                script = {"lines": [{"start": 1, "end": 2, "text": "Hello."}]}
                if p == parts[1]:
                    script["lines"][0].update(text="Heh-lo.", subtitle="Hello.")
                    # Starts in the reading linger, after the speech window.
                    script["subtitle_layout"] = [{"start": 2.1, "end": 4, "top": 0.19}]
                (folder / "script.json").write_text(json.dumps(script), encoding="utf-8")
            out = root / "assembled.mkv"
            styled, forced = out.with_suffix(".en.ass"), out.with_suffix(".signs.ass")
            forced.write_text("stale", encoding="utf-8")
            with (
                patch.object(core, "ROOT", root),
                patch.object(core, "WORK", root / "work"),
                patch.object(assemble, "out_dir", return_value=root),
                patch.object(
                    assemble, "probe", return_value={"streams": [{"codec_type": "video", "width": 1280, "height": 720}]}
                ),
                patch.object(sys, "argv", ["media.py assemble", "sample", "--subtitles", "--out", str(out)]),
                patch.dict("os.environ", {"DUB_RESULT_FILE": str(root / "assemble.result.json")}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                assemble.main()
                # The runner delivers the file media.py assemble reports, not one read from its output.
                reported = json.loads((root / "assemble.result.json").read_text(encoding="utf-8"))
                self.assertEqual(reported, {"output": str(out)})
                text = styled.read_text(encoding="utf-8-sig")
                self.assertIn("0:00:11.00,0:00:12.50,Dialogue,,0,0,0,,{\\an8\\pos(640,137)}Hello.", text)
                self.assertIn("0:00:01.00,0:00:02.50,Dialogue,,0,0,0,,Hello.", text)
                plain = out.with_suffix(".en.srt").read_text(encoding="utf-8")
                self.assertNotIn("\\pos", plain)
                self.assertEqual(plain.count("Hello."), 2)
                self.assertFalse(forced.exists())
                path = root / "work/sample-02/script.json"
                script = json.loads(path.read_text(encoding="utf-8"))
                script["signs"] = [
                    {
                        "start": 5,
                        "end": 9,
                        "seen": [5.2, 8.8],
                        "text": "Station",
                        "box": [0.1, 0.2, 0.3, 0.25],
                        "box_end": [0.5, 0.2, 0.7, 0.25],
                    }
                ]
                path.write_text(json.dumps(script), encoding="utf-8")
                assemble.main()
                text = styled.read_text(encoding="utf-8-sig")
                self.assertIn("0:00:15.00,0:00:19.00,Sign", text)
                self.assertIn("\\move(256,162,768,162,200,3800)", text)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["signs"][0]["seen"], [5.2, 8.8])
                del script["signs"]
                del script["subtitle_layout"]
                path.write_text(json.dumps(script), encoding="utf-8")
                assemble.main()
                self.assertFalse(styled.exists())
                self.assertFalse(forced.exists())


def video_times(path):
    """When a file's first video frames play, in its own timestamps, in playing order."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#60", "-show_entries",
           "packet=pts_time", "-of", "json", str(path)]  # fmt: skip
    packets = json.loads(subprocess.check_output(cmd))["packets"]
    return sorted(float(p["pts_time"]) for p in packets if "pts_time" in p)


class ProvenanceTests(unittest.TestCase):
    def test_version_identifies_the_packaging_checkout_and_modes_follow_playback_order(self):
        commit = "1234567890abcdef" * 2 + "12345678"
        with patch.object(provenance, "checkout_commit", return_value=commit):
            tags = deliver.dub_metadata(
                "example-director",
                "example-engine",
                pair=("es", "en"),
                voices=["actor", "american"],
                default="american",
            )
        self.assertEqual(tags["DUB_TOOL"], "Dub Anything")
        self.assertEqual(tags["DUB_ANYTHING_VERSION"], "git-1234567890ab")
        self.assertEqual(tags["DUB_ANYTHING_COMMIT"], commit)
        self.assertEqual(tags["DUB_VOICE_MODES"], "american, actor")
        comment = provenance.container_tags(tags, {})["COMMENT"]
        self.assertIn("Dub Anything (git-1234567890ab)", comment)
        self.assertIn("Spanish to English", comment)
        self.assertIn("example-director", comment)
        self.assertIn("example-engine", comment)

    def test_exported_source_does_not_borrow_a_parent_checkout_version(self):
        parent = f"{provenance.ROOT.parent}\n{'a' * 40}\n"
        for result in (parent, FileNotFoundError()):
            with self.subTest(result=result), patch.object(subprocess, "check_output", side_effect=[result]):
                tags = deliver.dub_metadata()
                self.assertEqual(tags["DUB_ANYTHING_COMMIT"], "unknown")
                self.assertEqual(tags["DUB_ANYTHING_VERSION"], "unknown")
                self.assertNotIn("unknown", provenance.summary(tags))

    def test_only_the_generated_comment_is_replaced_on_a_second_delivery(self):
        tags = deliver.dub_metadata("earlier", "example-engine")
        first = provenance.container_tags(tags, {})
        later = {**tags, "DUB_DIRECTOR_MODEL": "revised"}
        self.assertIn("revised", provenance.container_tags(later, first)["COMMENT"])
        first["COMMENT"] += " with my own notes"
        self.assertNotIn("COMMENT", provenance.container_tags(later, first))
        self.assertNotIn("COMMENT", provenance.container_tags(later, {"comment": "Source notes"}))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class LayoutDeliveryTests(unittest.TestCase):
    def test_dub_metadata_survives_packaging_with_source_tags(self):
        for ext in ("mp4", "mkv", "mov", "m4v"):
            with self.subTest(ext=ext), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                source = root / f"sample.{ext}"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=1",
                                "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac",
                                "-metadata", "title=Source title", "-shortest", str(source)], check=True)  # fmt: skip
                base = root / f"assembly.{ext}"
                shutil.copyfile(source, base)
                base.with_suffix(".en.srt").write_text("1\n00:00:00,100 --> 00:00:00,900\nHello.\n", encoding="utf8")
                tags = deliver.dub_metadata("example-director", "example-engine")
                self.assertRegex(tags["DUB_DATE"], r"^\d{4}-\d{2}-\d{2}$")
                self.assertEqual(tags["DUB_DIRECTOR_MODEL"], "example-director")
                self.assertEqual(tags["DUB_VOICE_MODELS"], "example-engine")
                out = deliver.deliver(source, {"actor": base}, "actor", metadata=tags)
                self.assertEqual(out.suffix, ".mkv")
                actual = {k.upper(): v for k, v in deliver.probe(out)["format"]["tags"].items()}
                self.assertEqual({k: actual[k] for k in tags}, tags)
                self.assertEqual(actual["TITLE"], "Source title")
                self.assertEqual(actual["COMMENT"], provenance.summary(tags))

    def test_long_signs_do_not_delay_overlapping_dialogue_packets(self):
        for subtitles_only in (False, True):
            with self.subTest(subtitles_only=subtitles_only), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                source = root / "Sample.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:rate=25:duration=90",
                                "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=90", "-c:v", "libx264",
                                "-c:a", "aac", "-shortest", str(source)], check=True)  # fmt: skip
                base = root / "sample.dubbed.mp4"
                shutil.copyfile(source, base)
                base.with_suffix(".en.srt").write_text(
                    "1\n00:00:01,000 --> 00:00:02,000\nFirst remark.\n\n", encoding="utf-8"
                )
                signs = [
                    {"start": 10, "end": 80, "text": "Location", "box": [0.1, 0.8, 0.4, 0.9]},
                    {"start": 20, "end": 23, "text": "Notice", "box": [0.5, 0.1, 0.7, 0.2]},
                    {"start": 85, "end": 88, "text": "Exit", "box": [0.5, 0.1, 0.7, 0.2]},
                ]
                dialogue = [(0, 0.5, "Before the sign.")]
                dialogue += [(12 + i * 0.75, 12.4 + i * 0.75, "A passing remark.") for i in range(80)]
                assemble.write_srt(base.with_suffix(".ja.srt"), [(a, b, "An original remark.") for a, b, _ in dialogue])
                ass.write(base.with_suffix(".en.ass"), 128, 72, dialogue, signs)
                if not subtitles_only:
                    ass.write(base.with_suffix(".signs.ass"), 128, 72, signs=signs)
                source_times = video_times(source)  # delivery replaces the source
                with contextlib.redirect_stdout(io.StringIO()):
                    out = (
                        deliver.deliver_subtitles(source, base)
                        if subtitles_only
                        else deliver.deliver(source, {"actor": base}, "actor")
                    )
                streams = deliver.probe(out)["streams"]
                video = {s["index"] for s in streams if s["codec_type"] == "video"}
                subs = {s["index"] for s in streams if s["codec_type"] == "subtitle"}
                packets = json.loads(
                    subprocess.check_output(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_packets",
                            "-show_entries",
                            "packet=stream_index,pts_time,dts_time",
                            "-of",
                            "json",
                            str(out),
                        ]
                    )
                )["packets"]
                # Matroska shifts every stream alike so none starts below zero: AAC's priming is a
                # packet 21 ms before zero. Times count from the video's frames, read after the
                # first: ffmpeg 4.4 writes that one, and the stream's start, at zero all the same.
                moved = [b - a for a, b in zip(source_times[1:9], video_times(out)[1:9])]
                shift = statistics.median(moved)
                latest_video = float("-inf")
                subtitle_starts = []
                for packet in packets:
                    if packet["stream_index"] in video:
                        latest_video = max(latest_video, float(packet.get("dts_time", packet["pts_time"])))
                    elif packet["stream_index"] in subs:
                        start = float(packet["pts_time"])
                        subtitle_starts.append(round(start - shift, 3))
                        self.assertLessEqual(
                            latest_video - start, 0.5, "Subtitle data arrived after its video playback time"
                        )
                self.assertIn(12.0, subtitle_starts)
                self.assertIn(42.0, subtitle_starts)

    def test_fonts_and_chapters_survive_both_deliveries(self):
        chapters = "".join(f"[CHAPTER]\nTIMEBASE=1/1\nSTART={t}\nEND={t + 1}\ntitle=Scene {t}\n" for t in (0, 1))
        for ext, subtitles_only in itertools.product(("mkv", "mp4"), (False, True)):
            with self.subTest(ext=ext, subtitles_only=subtitles_only), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                source, base = root / f"Sample.{ext}", root / "sample.dubbed.mp4"
                (root / "chapters.txt").write_text(";FFMETADATA1\n" + chapters, encoding="utf-8")
                (root / "font.ttf").write_bytes(b"A font.")
                font = ["-attach", str(root / "font.ttf"), "-metadata:s:t", "mimetype=application/x-truetype-font"]
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=2",
                                "-f", "lavfi", "-i", "sine=duration=2", "-i", str(root / "chapters.txt"),
                                "-map", "0", "-map", "1", "-map_metadata", "2", "-c:v", "libx264", "-c:a", "aac",
                                *(font if ext == "mkv" else []), str(source)], check=True)  # fmt: skip
                before = deliver.probe(source)["streams"]
                self.assertEqual(before[2]["codec_type"], "attachment" if ext == "mkv" else "data")
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:v", "-map", "0:a", "-c", "copy",
                                str(base)], check=True)  # fmt: skip
                assemble.write_srt(base.with_suffix(".en.srt"), [(0.5, 1.5, "Hello.")])
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    if subtitles_only:
                        out = deliver.deliver_subtitles(source, base)
                    else:
                        out = deliver.deliver(source, {"actor": base}, "actor")
                after = deliver.probe(out)["streams"]
                fonts = [[s["extradata_hash"] for s in x if s["codec_type"] == "attachment"] for x in (before, after)]
                self.assertEqual(fonts[0], fonts[1])
                self.assertEqual("leaving out stream 2 (data" in printed.getvalue(), ext == "mp4")
                shown = subprocess.check_output(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", str(out)])
                titles = [c["tags"]["title"] for c in json.loads(shown)["chapters"]]
                self.assertEqual(titles, ["Scene 0", "Scene 1"])

    def test_a_copy_that_differs_leaves_the_source_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dub = self.dub_and_film(pathlib.Path(tmp))
            files = sorted(source.parent.iterdir())
            for package in (self.deliver, deliver.deliver_subtitles):
                with (
                    patch.object(deliver, "md5", side_effect=lambda path, index: f"{path}"),
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertRaisesRegex(SystemExit, "changed in the copy"),
                ):
                    package(source, dub)
                self.assertEqual(sorted(source.parent.iterdir()), files)

    def dub_and_film(self, root):
        """A film without a lead-in before its sound, and a dub for it, whose AAC encoder needs one."""
        source, dub = root / "Sample.mkv", root / "sample.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=2",
                        "-f", "lavfi", "-i", "sine=duration=2:r=48000", "-c:v", "libx264", "-c:a", "pcm_s16le",
                        str(source)], check=True)  # fmt: skip
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(source), "-c:v", "copy", "-c:a", "aac", str(dub)], check=True
        )
        dub.with_suffix(".en.srt").write_text("1\n00:00:01,000 --> 00:00:01,900\nHello.\n", encoding="utf-8")
        return source, dub

    def against_the_picture(self, path):
        """Where each other track starts, in s from the film's sixth stored picture."""
        found = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time",
                                         "-of", "json", str(path)])  # fmt: skip
        times = {}
        for packet in json.loads(found)["packets"]:
            times.setdefault(packet["stream_index"], []).append(float(packet["pts_time"]))
        return [times[i][0] - times[0][5] for i in sorted(times) if i]

    def deliver(self, film, dub):
        with contextlib.redirect_stdout(io.StringIO()):
            return deliver.deliver(film, {"actor": dub}, "actor")

    def test_delivering_again_keeps_the_tracks_in_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            film, dub = self.dub_and_film(pathlib.Path(tmp))
            film = self.deliver(film, dub)
            first = self.against_the_picture(film)
            for _ in range(2):
                film = self.deliver(film, dub)
                for now, before in zip(self.against_the_picture(film), first, strict=True):
                    self.assertAlmostEqual(now, before, delta=0.0021)

    def test_a_dub_moves_along_with_a_film_that_an_earlier_delivery_moved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            source, dub = self.dub_and_film(root)
            wanted = self.against_the_picture(dub)[0]
            film = root / "Sample (dubbed).mkv"  # everything 80 ms later, but for the first dub
            subprocess.run(["ffmpeg", "-v", "error", "-itsoffset", "0.08", "-i", str(source), "-i", str(source),
                            "-map", "0:v", "-map", "1:a", "-map", "0:a", "-c", "copy",
                            "-metadata:s:a:0", "title=English dub (actor's voice)", str(film)], check=True)  # fmt: skip
            self.assertAlmostEqual(deliver.moved(film, dub), 0.08, delta=0.0021)
            self.assertAlmostEqual(deliver.moved(source, dub), 0, delta=0.0011)
            before = self.against_the_picture(film)[1]
            starts = self.against_the_picture(self.deliver(film, dub))
            self.assertEqual(len(starts), 3)
            self.assertAlmostEqual(starts[0], wanted, delta=0.0021)  # the dub
            self.assertAlmostEqual(starts[1], before, delta=0.0021)  # the original
            self.assertAlmostEqual(starts[2] - starts[0], 1.0 + 0.0213, delta=0.0021)  # the subtitles

    def test_mixed_variants_keep_styled_layout_without_a_forced_sign_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            source = root / "Sample.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=1",
                            "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac",
                            "-metadata", "comment=Source notes", "-shortest", str(source)], check=True)  # fmt: skip
            dubs = {v: root / f"sample.{v}.mp4" for v in ("actor", "american")}
            for path in dubs.values():
                shutil.copyfile(source, path)
                path.with_suffix(".en.srt").write_text("1\n00:00:00,100 --> 00:00:00,900\nHello.\n\n", encoding="utf-8")
            ass.write(
                dubs["american"].with_suffix(".en.ass"),
                128,
                72,
                [(0.1, 0.9, "Hello.")],
                subtitle_layout=[{"start": 0, "end": 1, "top": 0.19}],
            )
            with contextlib.redirect_stdout(io.StringIO()):
                out = deliver.deliver(source, dubs, "actor")
            self.assertEqual(out.suffix, ".mkv")

            def subtitle_tracks(path):
                info = json.loads(
                    subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
                )
                return [s for s in info["streams"] if s["codec_type"] == "subtitle"]

            tracks = subtitle_tracks(out)
            self.assertEqual([s["codec_name"] for s in tracks], ["subrip", "ass"])
            self.assertFalse(any(s.get("disposition", {}).get("forced") for s in tracks))
            self.assertEqual(
                [deliver.name_of(s) for s in tracks], ["English (actor-voice dub)", "English (American dub)"]
            )
            # A nondefault variant can also supply a real signs-only track.
            ass.write(
                dubs["american"].with_suffix(".signs.ass"),
                128,
                72,
                signs=[{"start": 0, "end": 1, "text": "Station", "box": [0.1, 0.1, 0.4, 0.2]}],
            )
            with contextlib.redirect_stdout(io.StringIO()):
                out = deliver.deliver(out, dubs, "actor")
            tags = {k.upper(): v for k, v in deliver.probe(out)["format"]["tags"].items()}
            self.assertEqual(tags["COMMENT"], "Source notes")
            self.assertEqual(tags["DUB_VOICE_MODES"], "actor, american")
            tracks = subtitle_tracks(out)
            self.assertEqual([s["codec_name"] for s in tracks], ["subrip", "ass", "ass"])
            self.assertEqual([s["disposition"]["forced"] for s in tracks], [0, 0, 1])


if __name__ == "__main__":
    unittest.main()
