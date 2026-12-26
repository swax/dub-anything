"""Explicit subtitle placement and the existing automatic sign avoidance."""

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.subtitles import ass


class DialogueLayoutTests(unittest.TestCase):
    def events(self, dialogue, signs=(), layout=(), burned=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "subtitles.ass"
            ass.write(path, 1000, 1000, dialogue, signs, subtitle_layout=layout, burned=burned)
            return [l for l in path.read_text(encoding="utf-8-sig").splitlines() if l.startswith("Dialogue: 0,")]

    def test_defaults_and_automatic_sign_avoidance_are_unchanged(self):
        (plain,) = self.events([(0, 2, "Hello.")])
        self.assertTrue(plain.endswith(",,Hello."))
        sign = {"start": 0, "end": 2, "text": "Platform", "box": [0.3, 0.85, 0.7, 0.97]}
        (moved,) = self.events([(0, 2, "Hello.")], [sign])
        self.assertTrue(moved.endswith("{\\an8}Hello."))
        top = {**sign, "box": [0.3, 0.02, 0.7, 0.15]}
        (blocked,) = self.events([(0, 2, "Hello.")], [sign, top])
        self.assertEqual(blocked, plain)

    def test_an_empty_line_keeps_a_signs_groups_apart(self):
        self.assertEqual(
            ass.escape("Music\\nAnna Lind \\n \\n\\nEditing\\nBen Holm\n"), r"Music\NAnna Lind\N\NEditing\NBen Holm"
        )
        sign = {"start": 0, "end": 2, "text": "One\\n\\nTwo", "box": [0.1, 0.1, 0.3, 0.9], "place": "page"}
        self.assertEqual(ass.layout(sign, 1000, 1000)[2], ["One", "", "Two"])

    def test_explicit_layout_overrides_signs_and_only_intersecting_cues(self):
        sign = {"start": 0, "end": 5, "text": "Platform", "box": [0.3, 0.85, 0.7, 0.97]}
        layout = [{"start": 2, "end": 4, "top": 0.19}, {"start": 3, "end": 4, "top": 0.25}]
        before, placed, last, after = self.events(
            [(0, 2, "Before."), (2, 3, "Placed."), (3, 4, "Last."), (4, 5, "After.")], [sign], layout
        )
        self.assertTrue(before.endswith("{\\an8}Before."))
        self.assertTrue(placed.endswith("{\\an8\\pos(500,190)}Placed."))
        self.assertTrue(last.endswith("{\\an8\\pos(500,250)}Last."))
        self.assertTrue(after.endswith("{\\an8}After."))

    def test_side_column_wraps_at_boundaries_around_its_own_centre(self):
        layout = [{"start": 0, "end": 1, "top": 0.6, "left": 0.65, "right": 0.95}]
        (event,) = self.events([(0, 1, "A lyric beside the credits.")], layout=layout)
        self.assertIn(",Dialogue,,650,50,0,,{\\an8\\pos(800,600)}", event)

    def test_burned_captions_move_the_lines_they_would_cover(self):
        cues = [(0, 2, "Before."), (2, 4, "With it."), (4, 6, "After."), (6, 8, "Later.")]
        events = self.events(cues, burned=[{"start": 2, "end": 4, "y": 0.89}])
        self.assertEqual([e.split(",,0,,")[-1].split(",,")[-1] for e in events][1], "{\\an8}With it.")
        self.assertTrue(all("{" not in event for i, event in enumerate(events) if i != 1))

    def test_a_captioned_film_keeps_its_subtitles_at_the_top(self):
        spans = [(0, 4, 0.89), (6, 8, 0.08), (8, 10, 0.9), (8, 10, 0.08)]
        burned = [{"start": a, "end": b, "y": y} for a, b, y in spans]
        cues = [(0, 2, "One."), (2, 4, "Two."), (4, 6, "Uncaptioned."), (6, 8, "Captioned above."), (8, 10, "Both.")]
        *home, above, both = self.events(cues, burned=burned)
        for event in home:
            self.assertIn("{\\an8}", event)
        self.assertTrue(above.endswith(",,Captioned above."))
        self.assertTrue(both.endswith("{\\an8\\pos(500,170)}Both."))

    def test_a_crowded_picture_takes_the_place_covered_for_the_shortest_time(self):
        rows = [{"start": 0, "end": 4, "y": y / 100} for y in range(15, 100, 5)]
        (event,) = self.events([(0, 4, "Hello.")], burned=[*rows, {"start": 0, "end": 1, "y": 0.06}])
        self.assertTrue(event.endswith("{\\an8}Hello."))

    def test_explicit_layout_overrides_burned_captions(self):
        layout, burned = [{"start": 0, "end": 2, "top": 0.5}], [{"start": 0, "end": 2, "y": 0.9}]
        (event,) = self.events([(0, 2, "Hello.")], layout=layout, burned=burned)
        self.assertTrue(event.endswith("{\\an8\\pos(500,500)}Hello."))


class SignMotionTests(unittest.TestCase):
    def sign(self, end_box, **extra):
        return {
            "start": 10,
            "end": 15,
            "text": "Room",
            "box": [0.3, 0.2, 0.35, 0.25],
            "box_end": end_box,
            **extra,
        }

    def test_small_pans_follow_pixel_positions_on_both_axes(self):
        for box, destination in [
            ([0.305, 0.2, 0.355, 0.25], "634,243"),
            ([0.3, 0.205, 0.35, 0.255], "624,248"),
        ]:
            with self.subTest(box=box):
                event = ass.sign_event(self.sign(box), 1920, 1080)
                self.assertIn(f"\\move(624,243,{destination})", event)

    def test_subpixel_motion_with_identical_rounded_anchors_stays_static(self):
        event = ass.sign_event(self.sign([0.30001, 0.2, 0.35001, 0.25]), 1920, 1080)
        self.assertIn("\\pos(624,243)", event)
        self.assertNotIn("\\move", event)

    def test_small_pan_keeps_explicit_motion_interval(self):
        event = ass.sign_event(self.sign([0.305, 0.2, 0.355, 0.25], seen=[11, 14]), 1920, 1080)
        self.assertIn("\\move(624,243,634,243,1000,4000)", event)


if __name__ == "__main__":
    unittest.main()
