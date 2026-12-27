"""Everything a job makes lives in its folder, work/jobs/<slug>/, what it can make again in bulk/;
clips prepped by hand keep work/<name>."""

import contextlib
import ctypes
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.jobs import cli as dub_anything
from dubbing import core
from dubbing.casting import embeddings, voicecast
from dubbing.casting import voices as voice_tool
from dubbing.jobs import commands, delivery, fingerprints, job_state, job_tools, reporting, scheduler, script_rows
from dubbing.media import deliver
from dubbing.subtitles import ass


class JobLayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.work = self.root / "work"
        self.jobs = self.root / "vs_jobs"
        self.patches = [
            patch.object(core, "ROOT", self.root),
            patch.object(core, "WORK", self.work),
            patch.object(core, "JOBS", self.jobs),
            patch.dict(job_tools.ENV),
        ]
        for p in self.patches:
            p.start()
        core.use_job(None)

    def tearDown(self):
        core.use_job(None)
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def new_job(self, slug, *flags, ext="mp4"):
        source = self.root / f"{slug}.{ext}"
        source.touch()
        argv = ["dub_anything.py", "new", str(source), "--slug", slug, *flags]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                dub_anything.main()
        self.assertEqual(stopped.exception.code, 0)
        core.use_job(None)
        return core.job_dir(slug)

    def test_new_job_keeps_what_it_can_make_again_in_bulk(self):
        home = self.new_job("show")
        job = job_state.load_job("show")
        original = self.root / "show.mp4"
        self.assertEqual(pathlib.Path(job["video"]), home / "bulk" / "media" / "show.mp4")
        self.assertTrue(pathlib.Path(job["video"]).exists())
        # Delivery replaces its source: a working copy in bulk/, before library publication.
        self.assertEqual(pathlib.Path(job["source"]), home / "bulk" / "media" / "source" / "show.mp4")
        self.assertTrue(pathlib.Path(job["source"]).exists())
        self.assertEqual(pathlib.Path(job["original"]), original.resolve())
        self.assertTrue(original.exists())
        for folder in ("parts", "scratch"):
            self.assertTrue((home / folder).is_dir(), folder)
        for folder in ("media", "logs"):
            self.assertFalse((home / folder).exists(), folder)
        self.assertEqual(core.split_dir("show"), home / "bulk" / "split")
        self.assertEqual(core.bulk_of(core.part_dir("show-01")), home / "bulk" / "parts" / "01")
        self.assertEqual(core.bulk_of(core.part_dir("show-01.us")), home / "bulk" / "parts" / "01.us")
        clip = self.work / "clip"
        self.assertEqual(core.bulk_of(clip), clip)  # a clip prepped by hand keeps everything together

    def test_a_working_copy_inside_the_job_is_used_as_is(self):
        home = core.job_dir("show")
        copy = home / "bulk" / "media" / "source" / "show.mp4"
        copy.parent.mkdir(parents=True)
        copy.touch()
        argv = ["dub_anything.py", "new", str(copy), "--slug", "show"]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                dub_anything.main()
        job = job_state.load_job("show")
        self.assertEqual(pathlib.Path(job["source"]), copy.resolve())
        self.assertNotIn("original", job)

    def test_part_names_resolve_into_the_job_and_back(self):
        home = self.new_job("show")
        self.assertEqual(core.part_dir("show-03"), home / "parts" / "03")
        self.assertEqual(core.part_dir("show-03.us"), home / "parts" / "03.us")
        self.assertEqual(core.part_name(home / "parts" / "03.us"), "show-03.us")
        self.assertEqual(core.active_job(), "show")
        # A clip prepped by hand, or a name whose job doesn't exist, keeps work/<name>.
        self.assertEqual(core.part_dir("clip"), self.work / "clip")
        self.assertEqual(core.part_dir("other-01"), self.work / "other-01")
        self.assertEqual(core.split_dir("film"), self.root / "videos" / "film-parts")

    def test_each_job_has_its_own_cast_and_lists_only_its_parts(self):
        self.new_job("first")
        self.new_job("second")
        for name in ("first-01", "second-01"):
            core.part_dir(name).mkdir(parents=True)
            (core.part_dir(name) / "script.json").write_text('{"lines": []}', encoding="utf-8")
        core.use_job("first")
        voicecast.update_voices(lambda v: v.update({"hero": {"from": "first-01", "clips": [[0, 1]]}}))
        self.assertEqual([n for n, _ in core.script_files()], ["first-01"])
        core.use_job("second")
        self.assertEqual(voicecast.load_voices(), {})
        self.assertEqual([n for n, _ in core.script_files()], ["second-01"])
        self.assertTrue((core.job_dir("first") / "voices.json").exists())
        self.assertFalse((self.work / "voices.json").exists())

    def test_a_later_job_borrows_an_earlier_cast_without_writing_it(self):
        self.new_job("ep01")
        core.use_job("ep01")
        voicecast.update_voices(lambda v: v.update({"hero": {"from": "ep01-01", "clips": [[0, 1]]}}))
        (core.job_dir("ep01") / "voices").mkdir()
        (core.job_dir("ep01") / "voices" / "hero.wav").write_bytes(b"RIFF")
        self.new_job("ep02", "--voices-from", "ep01")
        core.use_job("ep02")
        self.assertIn("hero", voicecast.load_voices())
        self.assertEqual(voicecast.voice_path("hero"), core.job_dir("ep01") / "voices" / "hero.wav")
        self.assertEqual(voicecast.voice_wav("hero"), core.job_dir("ep01") / "voices" / "hero.wav")
        with self.assertRaises(SystemExit):
            voice_tool.add("hero", "ep02-01", "[[0, 1]]", "words", False)
        voicecast.update_voices(lambda v: v.update({"guest": {"from": "ep02-01", "clips": [[0, 1]]}}))
        self.assertNotIn("guest", json.loads((core.job_dir("ep01") / "voices.json").read_text(encoding="utf-8")))

    def test_a_fallback_reference_joins_its_character(self):
        from dubbing.casting import references

        self.new_job("ep01")
        core.use_job("ep01")
        voicecast.update_voices(lambda v: v.update({"hero": {"from": "ep01-01", "clips": [[0, 1]]}}))
        with patch.object(voice_tool, "voice_wav", return_value="built.wav"):
            voice_tool.add("hero_fb", "ep01-01", "[[2, 5]]", "words", False, "hero")
            voice_tool.add("hero_fb2", "ep01-01", "[[6, 9]]", "words", False, "hero_fb")
            with self.assertRaises(SystemExit):
                voice_tool.add("nobody_fb", "ep01-01", "[[2, 5]]", "words", False, "nobody")
            with self.assertRaises(SystemExit):
                voice_tool.add("loop", "ep01-01", "[[2, 5]]", "words", False, "loop")
        cast = voicecast.load_voices()
        self.assertEqual((cast["hero_fb"]["register_of"], cast["hero_fb"]["register"]), ("hero", "conversation"))
        self.assertEqual(cast["hero_fb2"]["register_of"], "hero")  # the character, not its other reference
        self.assertNotIn("nobody_fb", cast)
        self.assertNotIn("loop", cast)
        mode = {"fallback_voices": {"hero": "hero_fb"}}
        self.assertEqual(references.fallback_voice({"voice": "hero"}, mode, cast), "hero_fb")

    def test_voices_from_must_name_an_existing_job(self):
        source = self.root / "x.mp4"
        source.touch()
        argv = ["dub_anything.py", "new", str(source), "--slug", "x", "--voices-from", "missing"]
        with patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as stopped:
            dub_anything.main()
        self.assertIn("missing", str(stopped.exception.code))

    def test_key_only_tools_find_the_job_whose_cast_has_the_keys(self):
        self.new_job("ep01")
        self.new_job("ep02")
        core.use_job("ep02")
        voicecast.update_voices(lambda v: v.update({"hero": {}, "rival": {}}))
        core.use_job(None)
        self.assertEqual(core.adopt_job(["hero", "rival"]), "ep02")
        core.use_job(None)
        self.assertIsNone(core.adopt_job(["hero", "stranger"]))
        self.assertEqual(core.adopt_job(["ep01-04", "hero"]), "ep01")

    def test_voicestudio_job_ids_are_named_for_their_part(self):
        self.assertEqual(core.new_vs_job_id("show-03.us"), "show-03-us")
        (self.jobs / "show-03").mkdir(parents=True)
        self.assertEqual(core.new_vs_job_id("show-03"), "show-03-2")

    def delivered_job(self, publish=True):
        home = self.new_job("show")
        split = home / "bulk" / "split"
        split.mkdir(parents=True)
        (split / "parts.json").write_text(json.dumps({"parts": [{"name": "show-01"}]}), encoding="utf-8")
        part = core.part_dir("show-01")
        part.mkdir(parents=True)
        (part / "script.json").write_text('{"lines": []}', encoding="utf-8")
        refs = core.bulk_of(part) / "refs"
        refs.mkdir(parents=True)
        (refs / "L01.wav").write_bytes(b"x" * 10)
        for name in ("show-01", "show-01-2", "showcase-01"):
            (self.jobs / name).mkdir(parents=True)
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"dub")
        job["delivered"] = {"path": str(out)}
        if publish:
            with contextlib.redirect_stdout(io.StringIO()):
                job["delivered"]["published"] = delivery.publish(job, out)
        job_state.save_job(job)
        return home, part

    def cleanup(self, **flags):
        args = types.SimpleNamespace(**{"slug": "show", "delete": False, "force": False, **flags})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = commands.cmd_cleanup(args)
        return code, out.getvalue()

    def test_cleanup_lists_then_deletes_only_bulk_and_the_jobs_voicestudio_folders(self):
        home, part = self.delivered_job()
        published = self.root / "show (dubbed).mkv"
        self.assertEqual(published.read_bytes(), b"dub")
        code, listing = self.cleanup()
        self.assertEqual(code, 0)
        self.assertIn("published, SHA-256 matches", listing)
        self.assertTrue((home / "bulk").is_dir())  # listing alone deletes nothing
        code, _ = self.cleanup(delete=True)
        self.assertEqual(code, 0)
        self.assertFalse((home / "bulk").exists())
        self.assertEqual(sorted(p.name for p in self.jobs.iterdir()), ["showcase-01"])
        for kept in (part / "script.json", home / "scratch", home / "job.json", published):
            self.assertTrue(kept.exists(), kept)
        self.assertGreater(job_state.load_job("show")["cleaned"]["freed"], 0)

    def test_cleanup_keeps_a_dub_that_exists_only_in_bulk(self):
        home, _ = self.delivered_job(publish=False)
        with self.assertRaises(SystemExit):
            self.cleanup(delete=True)
        self.assertTrue((home / "bulk").is_dir())
        code, _ = self.cleanup(delete=True, force=True)
        self.assertFalse((home / "bulk").exists())

    @unittest.skipUnless(os.name == "nt", "Windows short path aliases")
    def test_cleanup_accepts_a_short_path_alias_without_following_links(self):
        long_root = self.root.resolve()
        get_short_path = ctypes.windll.kernel32.GetShortPathNameW
        get_short_path.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        get_short_path.restype = ctypes.c_uint32
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_short_path(str(long_root), buffer, len(buffer))
        if not length or length >= len(buffer) or pathlib.Path(buffer.value) == long_root:
            self.skipTest("The test directory has no short path alias")
        self.root = pathlib.Path(buffer.value)
        self.work, self.jobs = self.root / "work", self.root / "vs_jobs"
        with (
            patch.object(core, "ROOT", self.root),
            patch.object(core, "WORK", self.work),
            patch.object(core, "JOBS", self.jobs),
        ):
            home, _ = self.delivered_job()
            code, _ = self.cleanup(delete=True)
            self.assertEqual(code, 0)
            self.assertFalse((home / "bulk").exists())
            self.assertFalse((long_root / "show.mp4").exists())
            self.assertTrue((long_root / "show (dubbed).mkv").exists())

    @unittest.skipUnless(os.name == "nt", "Windows case-insensitive paths")
    def test_cleanup_accepts_a_case_alias(self):
        self.root = pathlib.Path(str(self.root).swapcase())
        self.work, self.jobs = self.root / "work", self.root / "vs_jobs"
        with (
            patch.object(core, "ROOT", self.root),
            patch.object(core, "WORK", self.work),
            patch.object(core, "JOBS", self.jobs),
        ):
            home, _ = self.delivered_job()
            code, _ = self.cleanup(delete=True)
            self.assertEqual(code, 0)
            self.assertFalse((home / "bulk").exists())
            self.assertTrue((self.root / "show (dubbed).mkv").exists())

    def test_cleanup_refuses_a_reparse_point_in_a_backend_ancestor(self):
        home, _ = self.delivered_job()
        lstat = pathlib.Path.lstat

        def reparse_info(path):
            result = lstat(path)
            if path == self.jobs:
                return types.SimpleNamespace(st_mode=result.st_mode, st_file_attributes=0x400)
            return result

        with patch.object(pathlib.Path, "lstat", reparse_info):
            code, _ = self.cleanup(delete=True)
        self.assertEqual(code, 1)
        self.assertTrue((self.jobs / "show-01").is_dir())
        self.assertFalse((home / "bulk").exists())

    def test_cleanup_refuses_a_linked_backend_root(self):
        home, _ = self.delivered_job()
        linked_jobs = self.root / "linked_jobs"
        try:
            linked_jobs.symlink_to(self.jobs, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Directory links unavailable: {error}")
        with patch.object(core, "JOBS", linked_jobs):
            code, _ = self.cleanup(delete=True)
        self.assertEqual(code, 1)
        self.assertTrue((self.jobs / "show-01").is_dir())
        self.assertFalse((home / "bulk").exists())

    def test_cleanup_refuses_a_mismatched_job_record(self):
        home, _ = self.delivered_job()
        job = job_state.load_job("show")
        core.save_json(home / "job.json", {**job, "slug": "showcase"})
        with self.assertRaisesRegex(SystemExit, "another job"):
            self.cleanup(delete=True)
        self.assertTrue((home / "bulk").is_dir())
        self.assertTrue((self.jobs / "showcase-01").is_dir())

    def test_cleanup_cannot_use_an_empty_or_sidecar_only_publication(self):
        home, _ = self.delivered_job()
        job = job_state.load_job("show")
        sidecar = self.root / "show.srt"
        sidecar.write_text("captions", encoding="utf-8")
        for files in ([], [{"path": str(sidecar), "sha256": fingerprints.file_sha256(sidecar)}]):
            job["delivered"]["published"]["files"] = files
            job_state.save_job(job)
            with self.assertRaisesRegex(SystemExit, "isn't verified"):
                self.cleanup(delete=True)
            self.assertTrue((home / "bulk").is_dir())

    def test_cleanup_rechecks_the_delivery_after_taking_the_run_lock(self):
        home, _ = self.delivered_job()
        previous = job_state.load_job("show")
        latest = {**previous, "delivered": {}}
        with (
            patch.object(job_state, "load_job", side_effect=[previous, latest]),
            self.assertRaisesRegex(SystemExit, "isn't verified"),
        ):
            self.cleanup(delete=True)
        self.assertTrue((home / "bulk").is_dir())

    def test_cleanup_refuses_when_the_published_dub_changed(self):
        home, _ = self.delivered_job()
        (self.root / "show (dubbed).mkv").write_bytes(b"something else")
        with self.assertRaises(SystemExit):
            self.cleanup(delete=True)
        self.assertTrue((home / "bulk").is_dir())

    def test_publishing_replaces_only_its_own_earlier_copy(self):
        self.new_job("show")
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"first")
        sidecar = out.with_name("show (dubbed).en.srt")
        sidecar.write_text("1", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            first = delivery.publish(job, out)
            self.assertFalse((self.root / "show.mp4").exists())
            self.assertEqual(
                [pathlib.Path(f["path"]).name for f in first["files"]], ["show (dubbed).mkv", "show (dubbed).en.srt"]
            )
            out.write_bytes(b"second")
            second = delivery.publish(job, out, first)  # its own earlier delivery: replaced
            self.assertEqual((self.root / "show (dubbed).mkv").read_bytes(), b"second")
            (self.root / "show (dubbed).mkv").write_bytes(b"the user's own file")
            self.assertIsNone(delivery.publish(job, out, second))  # changed since: left alone
        self.assertEqual((self.root / "show (dubbed).mkv").read_bytes(), b"the user's own file")
        self.assertFalse(list(self.root.glob(".*.partial")))

    def test_replaces_an_mkv_with_a_suffixed_copy_and_can_revise_it(self):
        self.new_job("show", "--director-model", "director-test", ext="mkv")
        job = job_state.load_job("show")
        self.assertEqual(job["director_model"], "director-test")
        original = pathlib.Path(job["original"])
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"dub")
        first = delivery.publish(job, out)
        target = original.with_name("show (dubbed).mkv")
        self.assertEqual(pathlib.Path(first["path"]), target)
        self.assertFalse(original.exists())
        self.assertEqual(target.read_bytes(), b"dub")
        out.write_bytes(b"styled dub")
        second = delivery.publish(job, out, first)
        self.assertEqual(pathlib.Path(second["path"]).read_bytes(), b"styled dub")
        self.assertEqual(pathlib.Path(second["path"]), target)

    def test_already_dubbed_input_is_replaced_without_another_suffix(self):
        self.new_job("show")
        job = job_state.load_job("show")
        original = pathlib.Path(job["original"])
        labelled = original.with_name("Film (1990) (dubbed).mkv")
        original.rename(labelled)
        job["original"] = str(labelled)
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"new dub")
        receipt = delivery.publish(job, out)
        self.assertEqual(pathlib.Path(receipt["path"]), labelled)
        self.assertEqual(labelled.read_bytes(), b"new dub")
        self.assertEqual(list(labelled.parent.glob("*.mkv")), [labelled])

    def test_suffixed_name_conflict_preserves_input_and_both_library_files(self):
        self.new_job("show")
        job = job_state.load_job("show")
        original = pathlib.Path(job["original"])
        other = original.with_suffix(".mkv")
        other.write_bytes(b"unrelated")
        target = original.with_name("show (dubbed).mkv")
        target.write_bytes(b"someone else's dub")
        out = pathlib.Path(job["source"]).with_name(target.name)
        out.write_bytes(b"my dub")
        self.assertIsNone(delivery.publish(job, out))
        self.assertTrue(original.exists())
        self.assertEqual(target.read_bytes(), b"someone else's dub")
        target.unlink()
        self.assertIsNotNone(delivery.publish(job, out))
        self.assertEqual(other.read_bytes(), b"unrelated")
        self.assertEqual(target.read_bytes(), b"my dub")

    def test_remaster_label_is_removed_from_library_video_and_sidecars(self):
        self.new_job("show")
        job = job_state.load_job("show")
        original = pathlib.Path(job["original"])
        source = original.with_name("Film (1990) - 作品 (4K Remaster).mp4")
        original.rename(source)
        job["original"] = str(source)
        out = pathlib.Path(job["source"]).with_name("remote (dubbed).mkv")
        out.write_bytes(b"dub")
        out.with_suffix(".en.srt").write_bytes(b"translation")
        target = source.with_name("Film (1990) - 作品 (dubbed).mkv")
        target.write_bytes(b"a different edition")
        self.assertIsNone(delivery.publish(job, out))
        self.assertTrue(source.exists())
        self.assertEqual(target.read_bytes(), b"a different edition")
        target.unlink()
        receipt = delivery.publish(job, out)
        self.assertEqual([pathlib.Path(f["path"]) for f in receipt["files"]], [target, target.with_suffix(".en.srt")])
        self.assertFalse(source.exists())

    def test_revision_migrates_only_the_verified_previous_unsuffixed_movie(self):
        for ext in ("mp4", "mkv"):
            with self.subTest(ext=ext):
                self.new_job(ext, ext=ext)
                job = job_state.load_job(ext)
                original = pathlib.Path(job["original"])
                original.unlink()
                old = original.with_suffix(".mkv")
                old.write_bytes(b"first dub")
                entry = {"path": str(old), "sha256": fingerprints.file_sha256(old)}
                previous = {"path": str(old), "files": [entry]}
                out = pathlib.Path(job["source"]).with_name(f"{ext} (dubbed).mkv")
                out.write_bytes(b"second dub")
                target = old.with_name(out.name)
                old.write_bytes(b"changed by the user")
                self.assertIsNone(delivery.publish(job, out, previous))
                self.assertFalse(target.exists())
                self.assertEqual(old.read_bytes(), b"changed by the user")
                old.write_bytes(b"first dub")
                receipt = delivery.publish(job, out, previous)
                self.assertEqual(pathlib.Path(receipt["path"]), target)
                self.assertEqual(target.read_bytes(), b"second dub")
                self.assertFalse(old.exists())

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_library_mkv_contains_the_recorded_models_and_positioned_subtitles(self):
        original = self.root / "show.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=1",
                        "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac",
                        "-shortest", str(original)], check=True)  # fmt: skip
        home = self.new_job("show", "--director-model", "director-test")
        job = job_state.load_job("show")
        part = home / "parts" / "01"
        core.save_json(part / "script.json", {"lines": [{"start": 0, "end": 1, "text": "Hello."}]})
        core.save_json(part / "generate-result.json", {"client": {"policy": {"engine": "speech-test"}}})
        assembly = home / "scratch" / "assembled.mp4"
        shutil.copyfile(original, assembly)
        signs = [{"start": 0, "end": 1, "text": "Exit", "box": [0.1, 0.1, 0.3, 0.3]}]
        ass.write(assembly.with_suffix(".en.ass"), 128, 72, [(0, 1, "Hello.")], signs)
        row = {"track": "English dub", "found": ["0:01:02.0: a click"], "rest": "in step: within 0.5 ms"}
        results = [(True, "", {"output": str(assembly)}), (True, "", {"film": [row]})]
        with patch.object(job_tools, "tool", side_effect=results) as tool:
            self.assertTrue(delivery.deliver_job(job, [{"name": "show-01"}]))
        checked = pathlib.Path(tool.call_args.args[2][3])
        self.assertEqual(checked.name, "show (dubbed).mkv")
        self.assertEqual(tool.call_args.args[2][4], str(core.job_dir("show")))
        library = original.with_name("show (dubbed).mkv")
        self.assertFalse(original.exists())
        done = job_state.load_job("show")["delivered"]
        self.assertEqual(done["published"]["files"][0]["sha256"], fingerprints.file_sha256(library))
        self.assertEqual(done["film"], [row])
        said = reporting.report(job_state.load_job("show"), [], quiet=True).read_text(encoding="utf-8")
        self.assertIn("## Needs attention\n\n- the finished film, English dub: 0:01:02.0: a click\n", said)
        self.assertIn("- The finished film, English dub: in step: within 0.5 ms\n", said)
        tags = deliver.probe(library)["format"]["tags"]
        self.assertEqual(tags["DUB_TOOL"], "Dub Anything")
        self.assertEqual(tags["DUB_SOURCE_LANGUAGE"], "ja")
        self.assertEqual(tags["DUB_TARGET_LANGUAGE"], "en")
        self.assertEqual(tags["DUB_VOICE_MODES"], "actor")
        self.assertIn("Dub Anything", tags["COMMENT"])
        self.assertIn("director-test", tags["COMMENT"])
        self.assertIn("speech-test", tags["COMMENT"])
        self.assertEqual(tags["DUB_DIRECTOR_MODEL"], "director-test")
        self.assertEqual(tags["DUB_VOICE_MODELS"], "speech-test")
        self.assertEqual({k: tags[k] for k in done["metadata"]}, done["metadata"])
        subtitles = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(library), "-map", "0:s:0",
                                             "-c", "copy", "-f", "ass", "-"])  # fmt: skip
        self.assertIn(b"\\pos(", subtitles)

    def test_changed_library_source_survives_for_both_input_containers(self):
        for ext in ("mp4", "mkv"):
            self.new_job(ext, ext=ext)
            job = job_state.load_job(ext)
            original = pathlib.Path(job["original"])
            original.write_bytes(b"new library edit")
            out = pathlib.Path(job["source"]).with_name(f"{ext} (dubbed).mkv")
            out.write_bytes(b"dub")
            self.assertIsNone(delivery.publish(job, out))
            self.assertEqual(original.read_bytes(), b"new library edit")
            self.assertFalse(original.with_name(out.name).exists())

    def test_subtitle_and_legacy_jobs_keep_separate_library_files(self):
        for slug, flags, suffix in (("subs", ["--voices", "none"], "subtitled"), ("legacy", [], "dubbed")):
            self.new_job(slug, *flags)
            job = job_state.load_job(slug)
            if slug == "legacy":
                del job["original_sha256"]
            self.assertNotIn("original_sha256", job)
            out = pathlib.Path(job["source"]).with_name(f"{slug} ({suffix}).mkv")
            out.write_bytes(b"delivery")
            receipt = delivery.publish(job, out)
            # Intake resolves the library directory, including Windows short names in TEMP.
            published = self.root.resolve() / out.name
            self.assertEqual(pathlib.Path(receipt["path"]), published)
            self.assertEqual(published.read_bytes(), b"delivery")
            self.assertEqual(pathlib.Path(job["original"]).read_bytes(), b"")

    def test_a_sidecar_conflict_is_found_before_publishing_the_video(self):
        self.new_job("show")
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"dub")
        sidecar = out.with_suffix(".en.srt")
        sidecar.write_bytes(b"translation")
        unrelated = self.root / "show (dubbed).en.srt"
        unrelated.write_bytes(b"the user's subtitles")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(delivery.publish(job, out))
        self.assertFalse((self.root / "show (dubbed).mkv").exists())
        self.assertEqual(unrelated.read_bytes(), b"the user's subtitles")

    def test_publishing_resumes_after_a_copy_was_verified_but_not_recorded(self):
        self.new_job("show")
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"dub")
        sidecar = out.with_suffix(".en.srt")
        sidecar.write_bytes(b"translation")
        target = self.root / "show (dubbed).mkv"
        target.write_bytes(b"dub")
        before = target.stat().st_mtime_ns
        with contextlib.redirect_stdout(io.StringIO()):
            published = delivery.publish(job, out)
        self.assertIsNotNone(published)
        self.assertEqual(target.stat().st_mtime_ns, before)
        self.assertEqual((self.root / "show (dubbed).en.srt").read_bytes(), b"translation")
        self.assertEqual(published["files"][0]["sha256"], fingerprints.file_sha256(target))

    def test_a_destination_changed_during_copy_is_preserved(self):
        self.new_job("show")
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"dub")
        target = self.root / "show (dubbed).mkv"
        copy = commands.shutil.copy2

        def changed(source, destination):
            copy(source, destination)
            target.write_bytes(b"another file arrived")

        with patch.object(commands.shutil, "copy2", side_effect=changed), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(delivery.publish(job, out))
        self.assertEqual(target.read_bytes(), b"another file arrived")
        self.assertFalse(list(self.root.glob(".*.partial")))

    def test_failed_republication_keeps_the_previous_receipt_for_a_retry(self):
        self.new_job("show")
        job = job_state.load_job("show")
        out = pathlib.Path(job["source"]).with_name("show (dubbed).mkv")
        out.write_bytes(b"first dub")
        sidecar = out.with_suffix(".en.srt")
        sidecar.write_bytes(b"first subtitles")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(delivery.delivered(job, out, "first-state", {}))
            previous = job["delivered"]["published"]
            out.write_bytes(b"second dub")
            sidecar.write_bytes(b"second subtitles")
            target = self.root / "show (dubbed).en.srt"
            target.write_bytes(b"the user's subtitles")
            metadata = {"DUB_DATE": "2026-01-02", "DUB_DIRECTOR_MODEL": "test-model"}
            with patch.object(job_tools, "tool", return_value=(False, "error: no such film", {})):
                self.assertFalse(delivery.delivered(job, out, "second-state", job["delivered"], metadata))
            saved = job_state.load_job("show")
            self.assertNotIn("published", saved["delivered"])
            self.assertEqual(saved["delivered"]["publication_previous"], previous)
            self.assertEqual((self.root / "show (dubbed).mkv").read_bytes(), b"first dub")
            # The user resolves the conflict by restoring their earlier sidecar.
            target.write_bytes(b"first subtitles")
            with (
                patch.object(fingerprints, "delivery_sha", return_value="second-state"),
                patch.object(job_tools, "tool", side_effect=AssertionError("the film was checked before")),
            ):
                self.assertTrue(delivery.deliver_job(saved, []))
            done = job_state.load_job("show")["delivered"]
            self.assertEqual(done["metadata"], metadata)
            self.assertEqual(done["film"][0]["found"], ["not checked: error: no such film"])
        self.assertEqual((self.root / "show (dubbed).mkv").read_bytes(), b"second dub")
        self.assertEqual(target.read_bytes(), b"second subtitles")
        self.assertNotIn("publication_previous", job_state.load_job("show")["delivered"])

    def lend_hero(self, built=True):
        """ep01 with a voice cut from its first part, whose stems are gone (cleaned up); ep02 borrows it."""
        self.new_job("ep01")
        core.use_job("ep01")
        voicecast.update_voices(lambda v: v.update({"hero": {"from": "ep01-01", "clips": [[0, 1]]}}))
        core.save_json(core.part_dir("ep01-01") / "segments.json", {"job_id": "ep01-01"})
        wav = core.job_dir("ep01") / "voices" / "hero.wav"
        if built:
            wav.parent.mkdir()
            wav.write_bytes(b"RIFF")
        self.new_job("ep02", "--voices-from", "ep01")
        core.use_job("ep02")
        return wav

    def test_a_borrowed_voice_is_never_rebuilt_from_the_lenders_deleted_stems(self):
        wav = self.lend_hero()
        # What dub.ensure_voice asks for before it uploads a voice's profile.
        self.assertEqual(voicecast.voice_wav("hero", rebuild=True), wav)
        self.assertFalse((core.job_dir("ep02") / "voices").exists())

    def test_borrowed_cast_uses_the_joined_recording_without_the_lenders_stems(self):
        import numpy as np

        wav = self.lend_hero()
        clip = np.ones(2 * embeddings.SR, dtype=np.float32)
        with patch("faster_whisper.audio.decode_audio", return_value=clip) as decode:

            def embed(samples):
                np.testing.assert_array_equal(samples, clip)
                return np.array([3.0, 4.0])

            centroids = embeddings.cast_centroids(embed, {"hero"}, exclude="ep02-01")
        decode.assert_called_once_with(str(wav), sampling_rate=embeddings.SR)
        np.testing.assert_allclose(centroids["hero"], [0.6, 0.8])
        self.assertEqual(embeddings.cast_centroids.counts["hero"], 1)
        self.assertFalse((core.job_dir("ep02") / "voices").exists())

    def test_missing_borrowed_recording_does_not_create_a_speaker_match(self):
        self.lend_hero(built=False)
        with patch.object(embeddings, "JOBS", self.jobs):
            self.assertEqual(embeddings.cast_centroids(None, {"hero"}), {})

    def test_a_borrowed_voice_that_was_never_built_says_what_is_missing(self):
        self.lend_hero(built=False)
        with self.assertRaises(SystemExit) as stopped:
            voicecast.voice_wav("hero", rebuild=True)
        self.assertIn("ep01-01", str(stopped.exception))
        self.assertIn("borrowed", str(stopped.exception))

    def test_a_job_made_before_per_job_casts_lends_its_voices_from_the_shared_cast(self):
        old = core.job_dir("oldshow")
        old.mkdir(parents=True)
        core.save_json(old / "job.json", {"slug": "oldshow", "voices": ["actor"]})
        shared = {
            "hero": {"from": "oldshow-03", "clips": [[0, 1]]},
            "pooled": {"clips": [["oldshow-07", 2, 3]]},
            "stranger": {"from": "othershow-01", "clips": [[0, 1]]},
        }
        core.save_json(self.work / "voices.json", shared)
        (self.work / "voices").mkdir()
        (self.work / "voices" / "hero.wav").write_bytes(b"RIFF")
        self.assertEqual(core.job_layout("oldshow"), "flat")
        self.new_job("ep02", "--voices-from", "oldshow")
        core.use_job("ep02")
        self.assertEqual(sorted(voicecast.load_voices()), ["hero", "pooled"])
        self.assertEqual(voicecast.voice_wav("hero", rebuild=True), self.work / "voices" / "hero.wav")

    def test_the_job_s_own_fallback_is_used_before_the_ones_it_borrows(self):
        def cast(slug, *borrowed, **more):
            self.new_job(slug, *(f"--voices-from={other}" for other in borrowed))
            core.use_job(slug)
            voicecast.update_voices(lambda voices: voices.update(more) or True)

        def fallback(clip):
            return {"from": clip, "clips": [[0, 4]], "register_of": "hero", "register": "conversation"}

        cast("ep01", hero={"from": "ep01-01", "clips": [[0, 9]]}, hero_fb=fallback("ep01-01"))
        cast("ep02", "ep01", hero_fb2=fallback("ep02-01"))
        cast("ep03", "ep01", "ep02")
        self.assertEqual(script_rows.fallbacks({"hero"}, voicecast.load_voices()), {"hero": "hero_fb2"})  # the nearest
        voicecast.update_voices(lambda voices: voices.update(hero_fb3=fallback("ep03-01")) or True)
        self.assertEqual(list(voicecast.load_voices())[:2], ["hero_fb3", "hero_fb2"])
        self.assertEqual(script_rows.fallbacks({"hero"}, voicecast.load_voices()), {"hero": "hero_fb3"})
        self.assertEqual([voicecast.is_borrowed(k) for k in ("hero_fb3", "hero_fb", "nobody")], [False, True, False])

    def earlier_job(self):
        """A delivered job as the version before bulk/ left it: media/, logs/ and each part's references in its folder."""
        home = self.new_job("show")
        (home / "bulk" / "media").rename(home / "media")
        (home / "bulk").rmdir()
        split = home / "media" / "split"
        split.mkdir()
        core.save_json(split / "parts.json", {"parts": [{"name": "show-01", "start": 0, "end": 9}]})
        (home / "logs").mkdir()
        (home / "logs" / "split.log").write_text("x", encoding="utf-8")
        part = home / "parts" / "01"
        (part / "refs").mkdir(parents=True)
        (part / "refs" / "L01.wav").write_bytes(b"x" * 10)
        (part / "script.json").write_text('{"lines": []}', encoding="utf-8")
        (self.jobs / "show-01").mkdir(parents=True)
        job = json.loads((home / "job.json").read_text(encoding="utf-8"))
        job["video"] = str(home / "media" / "show.mp4")
        job["delivered"] = {"path": str(self.root / "show.mkv"), "at": "then"}
        core.save_json(home / "job.json", job)
        return home, part

    def test_a_job_made_before_bulk_still_finds_its_split_logs_and_references(self):
        home, part = self.earlier_job()
        self.assertEqual(core.job_layout("show"), "folder")
        self.assertEqual(core.split_dir("show"), home / "media" / "split")
        self.assertEqual(core.logs_dir("show"), home / "logs")
        self.assertEqual(core.bulk_of(part), part)
        self.assertEqual([p["name"] for p in job_state.parts(job_state.load_job("show"))], ["show-01"])

    def test_cleanup_of_a_job_made_before_bulk_deletes_what_bulk_holds_now(self):
        home, part = self.earlier_job()
        _, listing = self.cleanup()
        self.assertIn(str(home / "media"), listing)
        self.assertIn("1 folders", listing)
        self.assertTrue((part / "refs").exists())  # listing alone deletes nothing
        code, _ = self.cleanup(delete=True, force=True)
        self.assertEqual(code, 0)
        for gone in (home / "media", home / "logs", part / "refs", self.jobs / "show-01"):
            self.assertFalse(gone.exists(), gone)
        for kept in (part / "script.json", home / "job.json", home / "scratch"):
            self.assertTrue(kept.exists(), kept)

    def test_a_job_made_before_job_folders_is_reported_not_run(self):
        old = core.job_dir("oldshow")
        old.mkdir(parents=True)
        job = {"slug": "oldshow", "source": "x.mp4", "voices": ["actor"], "delivered": {"at": "then"}}
        core.save_json(old / "job.json", job)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            commands.cmd_status(types.SimpleNamespace(slug="oldshow"))
        self.assertIn("made before a job kept its work in its own folder", out.getvalue())
        self.assertNotIn("not split yet", out.getvalue())
        for command in (scheduler.cmd_run, commands.cmd_cleanup):
            with self.assertRaises(SystemExit) as stopped:
                command(types.SimpleNamespace(slug="oldshow", watch=False, delete=False, force=False))
            self.assertIn("made before", str(stopped.exception))


if __name__ == "__main__":
    unittest.main()
