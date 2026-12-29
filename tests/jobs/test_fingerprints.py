"""A remark costs no render: fingerprints cover what is rendered and delivered."""

import contextlib
import copy
import hashlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.casting import voicecast
from dubbing.jobs import commands, directed_script, fingerprints, job_state


def script():
    return {
        "lines": [
            {"start": 0.0, "end": 2.0, "voice": "speaker_a", "ja": "荷物が届きました。", "text": "The parcel is here."},
            {"start": 3.0, "end": 5.0, "voice": "speaker_b", "ja": "ありがとう。", "text": "Thank you very much."},
        ],
        "render": {"fill": True, "voice": "actor"},
    }


class RenderFingerprintTests(unittest.TestCase):
    def test_remarks_leave_the_render_alone(self):
        before = fingerprints.script_sha(script())
        noted = script()
        noted["lines"][0].update(listen="speaker_a or the neighbour?", note="heard twice", notes=["checked"])
        noted.update(notes="scene at the door", listen="the whole part", ready=True, signs=[{"text": "Station"}])
        self.assertEqual(fingerprints.script_sha(noted), before)

    def test_what_a_render_reads_changes_it(self):
        before = fingerprints.script_sha(script())
        for change in (
            lambda s: s["lines"][0].update(text="The parcel has come."),
            lambda s: s["lines"][0].update(end=2.4),
            lambda s: s["lines"][1].update(voice="speaker_a"),
            lambda s: s["lines"][1].update(ja="ありがとうございます。"),
            lambda s: s["lines"][1].update(take=2),
            lambda s: s["render"].update(fill=False),
            # A field no script knows: a new take rather than a stale one.
            lambda s: s["lines"][0].update(whispered=True),
        ):
            changed = script()
            change(changed)
            self.assertNotEqual(fingerprints.script_sha(changed), before)

    def test_american_words_render_the_american_voice_only(self):
        plain, worded = script(), script()
        worded["lines"][0]["text_us"] = "The package is here."
        self.assertEqual(fingerprints.script_sha(worded), fingerprints.script_sha(plain))
        self.assertNotEqual(
            fingerprints.script_sha(directed_script.derived_script(worded, "american")),
            fingerprints.script_sha(directed_script.derived_script(plain, "american")),
        )

    def test_fingerprint_stays_what_recorded_states_hold(self):
        self.assertEqual(fingerprints.script_sha(script()), "e2f931fa46c2")


class VoiceFingerprintTests(unittest.TestCase):
    VOICES = {
        "speaker_a": {"from": "sample-01", "clips": [[1.0, 4.5], ["sample-02", 8.0, 11.0]], "ref_text": "こんにちは。"},
        "speaker_a_calm": {
            "from": "sample-01",
            "clips": [[20.0, 24.0]],
            "ref_text": "そうですか。",
            "register_of": "speaker_a",
            "register": "calm",
            "reference_selection": "neutral4",
        },
    }

    def sig(self, voices, key):
        with patch.object(voicecast, "load_voices", return_value=voices):
            return voicecast.voice_sig(key), voicecast.line_id({"voice": key, "text": "The parcel is here."})

    def test_unchanged_entry_keeps_its_earlier_fingerprint(self):
        for key, spec in self.VOICES.items():
            earlier = hashlib.sha1(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            self.assertEqual(self.sig(self.VOICES, key)[0], earlier)

    def test_remark_keeps_the_voice_and_its_takes(self):
        noted = copy.deepcopy(self.VOICES)
        noted["speaker_a"].update(note="the landlord; second clip is from the phone call", notes=["v1"], listen="?")
        self.assertEqual(self.sig(noted, "speaker_a"), self.sig(self.VOICES, "speaker_a"))

    def test_changed_reference_makes_the_takes_again(self):
        before = self.sig(self.VOICES, "speaker_a")
        for change in (
            lambda v: v["clips"].append([30.0, 33.0]),
            lambda v: v.update(ref_text="こんにちは、皆さん。"),
            lambda v: v.update(profile="existing-profile"),
        ):
            changed = copy.deepcopy(self.VOICES)
            change(changed["speaker_a"])
            sig, lid = self.sig(changed, "speaker_a")
            self.assertNotEqual(sig, before[0])
            self.assertNotEqual(lid, before[1])


class RecordedFingerprintTests(unittest.TestCase):
    """What a final part's record and a delivery's still hold after a change."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.part = {"name": "sample-01", "start": 0}
        self.work = self.root / self.part["name"]
        self.work.mkdir()
        self.script = script()
        self.script["ready"] = True
        self.script["lines"][0]["listen"] = "speaker_a or the neighbour?"
        self.script["lines"][0]["text_us"] = "The package is here."
        self.job = {"slug": "sample", "source": "sample.mp4", "langs": ["ja", "en"], "voices": ["actor"]}
        self.voices = {"speaker_a": {"clips": [[1.0, 2.0]]}, "speaker_b": {"clips": [[3.0, 4.0]]}}
        for patcher in (
            patch.object(core, "WORK", self.root),
            patch.object(job_state, "parts", return_value=[self.part]),
            patch.object(job_state, "job_dir_of", return_value=None),
            patch.object(job_state, "load_job", return_value=self.job),
            patch.object(fingerprints, "load_voices", side_effect=lambda: self.voices),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write("script.json", self.script)
        self.write(
            "state.json",
            {
                "script": fingerprints.script_sha(self.script),
                "cast": fingerprints.cast_sha(self.script),
                "stage": "final",
                "round": 1,
                "qa_take_hashes": {"Lfirst": "aa", "Lsecond": "bb"},
            },
        )

    def write(self, name, value):
        (self.work / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def state(self):
        return json.loads((self.work / "state.json").read_text(encoding="utf-8"))

    def status(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(fingerprints, "finished", return_value=True):
            commands.cmd_status(types.SimpleNamespace(slug="sample"))
        return output.getvalue()

    def test_final_part_stays_final_through_a_new_remark(self):
        self.script["lines"][1]["listen"] = "the name may be wrong"
        self.script["lines"][0]["text_us"] = "Your package is here."
        self.write("script.json", self.script)
        self.assertIn("actor: final r1", self.status())
        self.script["lines"][1]["text"] = "Thanks a lot."
        self.write("script.json", self.script)
        self.assertIn("actor: script changed; render pending", self.status())

    def test_rebuilt_voice_is_rendered_again(self):
        self.voices["speaker_b"]["note"] = "from the kitchen scene"
        self.assertIn("actor: final r1", self.status())
        self.voices["speaker_b"]["clips"] = [[3.0, 5.0]]
        self.assertIn("actor: a voice changed; render pending", self.status())

    def test_a_remark_delivers_nothing_again(self):
        before = fingerprints.delivery_sha(self.job, [self.part])
        self.script["lines"][1]["listen"] = "the name may be wrong"
        self.script["notes"] = "heard on the second viewing"
        self.script.pop("ready")
        self.write("script.json", self.script)
        self.assertEqual(fingerprints.delivery_sha(self.job, [self.part]), before)

    def test_what_a_delivery_carries_changes_it(self):
        before = fingerprints.delivery_sha(self.job, [self.part])
        self.script["signs"] = [{"start": 0, "end": 2, "text": "Station", "note": "platform two"}]
        self.write("script.json", self.script)
        signed = fingerprints.delivery_sha(self.job, [self.part])
        self.assertNotEqual(signed, before)
        self.script["signs"][0]["note"] = "platform three"
        self.write("script.json", self.script)
        self.assertEqual(fingerprints.delivery_sha(self.job, [self.part]), signed)
        self.write("state.json", {**self.state(), "qa_take_hashes": {"Lfirst": "aa", "Lsecond": "cc"}})
        self.assertNotEqual(fingerprints.delivery_sha(self.job, [self.part]), signed)


if __name__ == "__main__":
    unittest.main()
